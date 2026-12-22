"""Restore-point buckets and Job keys in Garage.

Each Agent has its own bucket, reached by the API through its own long-lived key.
Each restore point Job gets a key of its own that expires, can reach only that
Agent's bucket, and is revoked once the restore point resolves.
"""

import hmac
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from injector import inject, singleton

from api.core.config import Config
from api.domains.restore_points.buckets import (
    BucketCredentials,
    RestorePointBucketRepository,
    RestorePointStorageUnavailable,
)
from api.domains.restore_points.models import RestorePointBucket
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.s3.provisioner import GarageProvisioner
from api.infrastructure.s3.restore_points import RestorePointObjects

logger = logging.getLogger(__name__)

JOB_KEY_PREFIX = "rp-job-"
# Garage drops the parts of an upload a killed Job never finished after this long.
ABORT_INCOMPLETE_UPLOADS_DAYS = 1
_PERMISSIONS = {"read": True, "write": True, "owner": False}
ARCHIVE_OBJECT_NAME = "archive.tar.zst"
TRANSFERRED_OBJECT_NAME = "archive.tar.gz"


def job_key_name(job_name: str) -> str:
    """Keys are named after the Job that uses them, so a finished Job's key can be found."""
    return f"{JOB_KEY_PREFIX}{job_name}"


def job_name_of_key(key_name: str) -> str | None:
    return key_name[len(JOB_KEY_PREFIX) :] if key_name.startswith(JOB_KEY_PREFIX) else None


def archive_object_key(restore_point_id: UUID) -> str:
    """The bucket is the Agent's own, so a restore point id is enough to name its archive."""
    return f"{restore_point_id}/{ARCHIVE_OBJECT_NAME}"


def transferred_object_key(restore_point_id: UUID) -> str:
    """Where a restore point moved from its volume keeps its archive: still gzip, copied unchanged."""
    return f"{restore_point_id}/{TRANSFERRED_OBJECT_NAME}"


def restore_point_id_of_object(key: str) -> UUID | None:
    head, _, _ = key.partition("/")
    try:
        return UUID(head)
    except ValueError:
        return None


@dataclass(frozen=True)
class JobKey:
    """What a restore point Job needs to reach its Agent's bucket."""

    bucket: str
    access_key: str
    secret_key: str = field(repr=False)
    expires_at: datetime


@inject
@singleton
@dataclass
class RestorePointBuckets:
    buckets: RestorePointBucketRepository
    config: Config
    provider: GarageProvisioner

    def objects(self, credentials: BucketCredentials) -> RestorePointObjects:
        return RestorePointObjects(
            self.config.artifact_s3_endpoint_url,
            credentials.name,
            credentials.access_key,
            credentials.secret_key,
        )

    def ready(self, agent_id: UUID, organization_id: UUID) -> RestorePointBucket:
        """The Agent's bucket, created now if this is its first restore point in Garage.

        Someone wants to use it, so an earlier failure's retry delay is not waited out: Garage
        may be back already. Its quota is brought to the current setting if that has changed.
        """
        if not self.config.artifact_s3_endpoint_url:
            raise RestorePointStorageUnavailable("Garage is not configured")
        row = self.buckets.ensure(agent_id, organization_id)
        if row.state != "READY":
            self.process(row.id, ignore_retry_delay=True)
            row = self.buckets.get(agent_id, organization_id)
        if row is None or row.state != "READY":
            raise RestorePointStorageUnavailable("The Agent's restore point storage could not be prepared")
        self._apply_quota(row)
        return row

    def _apply_quota(self, row: RestorePointBucket) -> None:
        """Give an existing bucket the current RESTORE_POINT_MAX_BYTES_PER_AGENT.

        Garage refuses an upload over the quota only once every byte is stored, so a bucket
        left on an old, smaller one would waste a whole capture that the setting allows.
        """
        info = self.provider.bucket(row.provider_id) if row.provider_id else None
        if info is None:
            raise RestorePointStorageUnavailable("The Agent's restore point bucket is missing from Garage")
        limit = self.config.restore_point_max_bytes_per_agent
        if (info.get("quotas") or {}).get("maxSize") != limit:
            self.provider.set_bucket_quota(info["id"], limit)

    def issue_job_key(self, row: RestorePointBucket, job_name: str, lifetime: timedelta) -> JobKey:
        """A key for one Job, allowed only on this Agent's bucket. Revoke it when the Job is done."""
        if row.state != "READY" or not row.provider_id:
            raise RestorePointStorageUnavailable("The Agent's restore point storage is not ready")
        expires_at = datetime.now(UTC) + lifetime
        key = self.provider.create_key(job_key_name(job_name), expires_at)
        try:
            self.provider.allow_bucket_key(row.provider_id, key["accessKeyId"])
            self.provider.add_local_alias(row.provider_id, key["accessKeyId"], row.name)
        except Exception:
            self.provider.delete_key(key["accessKeyId"])
            raise
        return JobKey(row.name, key["accessKeyId"], key["secretAccessKey"], expires_at)

    def revoke_job_key(self, access_key: str) -> None:
        self.provider.delete_key(access_key)

    def job_keys(self, row: RestorePointBucket) -> list[tuple[str, str]]:
        """(access key, Job name) of every Job key that can reach this bucket."""
        info = self.provider.bucket(row.provider_id) if row.provider_id else None
        if info is None:
            return []
        found = []
        for key in info["keys"]:
            job_name = job_name_of_key(key["name"])
            if job_name is not None and key["accessKeyId"] != row.access_key:
                found.append((key["accessKeyId"], job_name))
        return found

    def revoke_job_keys(self, row: RestorePointBucket, job_name: str) -> int:
        """Revoke the key of one Job, once it has finished. Safe to run again."""
        revoked = 0
        for access_key, name in self.job_keys(row):
            if name == job_name:
                self.provider.delete_key(access_key)
                revoked += 1
        return revoked

    def key_bucket(self, row: RestorePointBucket) -> str | None:
        """The bucket the API's key reaches, after checking it reaches nothing else."""
        key = self.provider.key(row.access_key)
        if key is None:
            return None
        secret = decrypt_token(row.secret_key_encrypted, self.config.agent_token_encryption_key)
        if (
            key["accessKeyId"] != row.access_key
            or key["permissions"]["createBucket"]
            or not hmac.compare_digest(key.get("secretAccessKey", ""), secret)
        ):
            raise ValueError("Unexpected restore-point bucket credential identity or authority")
        buckets = key["buckets"]
        if not buckets:
            return None
        if (
            len(buckets) != 1
            or buckets[0]["globalAliases"]
            or buckets[0]["localAliases"] != [row.name]
            or buckets[0]["permissions"] != _PERMISSIONS
        ):
            raise ValueError("Restore-point bucket credential is not isolated to its Agent")
        if row.provider_id and buckets[0]["id"] != row.provider_id:
            raise ValueError("Restore-point bucket provider identity changed")
        return buckets[0]["id"]

    def provision(self, row: RestorePointBucket) -> None:
        if self.provider.key(row.access_key) is None:
            self.provider.import_key(
                row.access_key,
                decrypt_token(row.secret_key_encrypted, self.config.agent_token_encryption_key),
                f"agent-restore-points:{row.organization_id}:{row.agent_id}",
            )
        provider_id = self.key_bucket(row)
        if provider_id is None:
            provider_id = self.provider.create_bucket(row.access_key, row.name)
        row.provider_id = provider_id
        if self.key_bucket(row) != provider_id:
            raise ValueError("Provisioned restore-point bucket permissions did not converge")
        self.provider.set_bucket_quota(provider_id, self.config.restore_point_max_bytes_per_agent)
        objects = self.objects(
            BucketCredentials(
                row.name,
                row.access_key,
                decrypt_token(row.secret_key_encrypted, self.config.agent_token_encryption_key),
            )
        )
        objects.abort_incomplete_uploads_after(ABORT_INCOMPLETE_UPLOADS_DAYS)
        row.state = "READY"

    def reclaim(self, row: RestorePointBucket) -> None:
        """Empty and delete a deleted Agent's bucket, then revoke every key that reached it."""
        row.state = "DELETING"
        provider_id = self.key_bucket(row) or row.provider_id
        if provider_id:
            info = self.provider.bucket(provider_id)
            if info is not None:
                others = [key for key in info["keys"] if key["accessKeyId"] != row.access_key]
                if any(not key["name"].startswith(JOB_KEY_PREFIX) for key in others):
                    raise ValueError("Refusing to reclaim a restore-point bucket another key can reach")
                for key in others:
                    self.provider.delete_key(key["accessKeyId"])
                if info["objects"] or info["unfinishedUploads"]:
                    if self.provider.key(row.access_key) is None:
                        raise ValueError("The bucket holds archives but its key is gone")
                    removed = self.objects(self.buckets.credentials(row)).empty()
                    logger.info("Removed %d archives from restore-point bucket %s", removed, row.id)
                self.provider.delete_bucket(provider_id)
        self.provider.delete_key(row.access_key)
        row.state = "DELETED"
        row.secret_key_encrypted = ""

    def process(self, bucket_id: UUID, *, ignore_retry_delay: bool = False) -> bool:
        """Provision or reclaim one bucket. False when it is not READY afterwards."""
        try:
            with self.buckets.operation(bucket_id, ignore_retry_delay=ignore_retry_delay) as work:
                if work is None:
                    return False
                row = work.bucket
                if work.owner_deleted:
                    self.reclaim(row)
                elif row.state == "PENDING":
                    self.provision(row)
                elif row.state == "DELETING":
                    raise ValueError("Deleted restore-point bucket owner unexpectedly became live")
                return row.state == "READY"
        except Exception as exc:
            logger.warning("Restore-point bucket operation %s will retry (%s)", bucket_id, type(exc).__name__)
            return False

    def run(self, limit: int = 100) -> int:
        """One bounded pass over the journal. Returns how many buckets are READY after it."""
        if not self.config.artifact_s3_endpoint_url:
            return 0
        return sum(self.process(bucket_id) for bucket_id in self.buckets.due(limit))
