"""Reconciliation work for restore point archives in Garage.

Run by the reconciliation pass on the jobs worker, never from a request. Garage errors and timeouts
never fail a restore point: only Garage answering that an archive does not exist does.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from injector import inject, singleton

from api.core.config import Config
from api.domains.restore_points.buckets import RestorePointBucketRepository
from api.domains.restore_points.constants import RESTORE_POINT_COPY_LOST_DETAIL, RESTORE_POINT_ORPHAN_MIN_AGE_SECONDS
from api.domains.restore_points.garage import (
    ABORT_INCOMPLETE_UPLOADS_DAYS,
    RestorePointBuckets,
    job_name_of_key,
    restore_point_id_of_object,
)
from api.domains.restore_points.repository import RestorePointRepository

logger = logging.getLogger(__name__)

MISSING_ARCHIVE_REASON = "The archive of this restore point is no longer in storage, so it cannot be used."
# READY archives checked per run, oldest check first.
VERIFY_LIMIT = 50
# Buckets listed per run for archives and uploads no restore point owns.
SWEEP_BUCKETS = 5


@dataclass
class GarageMaintenanceResult:
    archives_missing: int = 0
    # Moved restore points whose copy was lost, pointed back at the old volume they still held.
    archives_returned: int = 0
    orphan_objects_deleted: int = 0
    uploads_aborted: int = 0
    keys_revoked: int = 0
    bucket_operations: int = 0
    failed: int = 0


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@inject
@singleton
@dataclass
class RestorePointGarageMaintenance:
    config: Config
    repository: RestorePointRepository
    buckets: RestorePointBuckets
    bucket_repository: RestorePointBucketRepository

    def enabled(self) -> bool:
        return bool(self.config.artifact_s3_endpoint_url)

    def run(self, live_job_names: set[str] | None, expired: Callable[[], bool]) -> GarageMaintenanceResult:
        """One bounded pass. `live_job_names` are the restore point Jobs still running,
        or None when the cluster could not be listed (Job keys are then left alone)."""
        result = GarageMaintenanceResult()
        if not self.enabled():
            return result
        for step in (
            self._run_journal,
            self._verify_archives,
            self._sweep_buckets,
        ):
            if expired():
                break
            step(result, expired)
        if live_job_names is not None and not expired():
            self._revoke_stale_job_keys(result, live_job_names, expired)
        return result

    def _run_journal(self, result: GarageMaintenanceResult, expired: Callable[[], bool]) -> None:
        """Provision buckets still PENDING; empty and delete those of Agents that are gone."""
        try:
            due = self.bucket_repository.due(limit=20)
        except Exception:
            result.failed += 1
            logger.warning("Could not load restore point buckets due for work", exc_info=True)
            return
        for bucket_id in due:
            if expired():
                break
            self.buckets.process(bucket_id)
            result.bucket_operations += 1

    def _verify_archives(self, result: GarageMaintenanceResult, expired: Callable[[], bool]) -> None:
        try:
            rows = self.repository.find_garage_rows_to_verify(VERIFY_LIMIT)
            buckets = self.bucket_repository.ready_for_agents({row.agent_id for row in rows})
        except Exception:
            result.failed += 1
            logger.warning("Could not load restore point archives to check", exc_info=True)
            return
        for row in rows:
            if expired():
                break
            bucket = buckets.get(row.agent_id)
            if bucket is None or not row.object_key:
                continue
            try:
                stored = self.buckets.objects(self.bucket_repository.credentials(bucket)).head(row.object_key)
                if stored is not None:
                    self.repository.mark_verified(row.id)
                elif row.pvc_name and self.repository.return_to_volume(row.id, RESTORE_POINT_COPY_LOST_DETAIL):
                    result.archives_returned += 1
                    logger.error("Garage lost the archive of restore point %s; it is back on its old volume", row.id)
                elif self.repository.mark_ready_row_failed(row.id, MISSING_ARCHIVE_REASON):
                    result.archives_missing += 1
            except Exception:
                result.failed += 1
                logger.warning("Could not check the archive of restore point %s", row.id, exc_info=True)

    def _sweep_buckets(self, result: GarageMaintenanceResult, expired: Callable[[], bool]) -> None:
        """Delete archives no restore point owns, and drop uploads a killed Job left behind."""
        now = datetime.now(UTC)
        object_cutoff = now - timedelta(seconds=RESTORE_POINT_ORPHAN_MIN_AGE_SECONDS)
        upload_cutoff = now - timedelta(days=ABORT_INCOMPLETE_UPLOADS_DAYS)
        try:
            buckets = self.bucket_repository.sample_ready(SWEEP_BUCKETS)
        except Exception:
            result.failed += 1
            logger.warning("Could not load restore point buckets to sweep", exc_info=True)
            return
        for bucket in buckets:
            if expired():
                break
            try:
                objects = self.buckets.objects(self.bucket_repository.credentials(bucket))
                listed = list(objects.objects())
                ids = {found for found in (restore_point_id_of_object(item.key) for item in listed) if found}
                known = self.repository.find_ids_keeping_archives(ids)
                for item in listed:
                    owner = restore_point_id_of_object(item.key)
                    if (owner is None or owner not in known) and item.last_modified <= object_cutoff:
                        objects.delete(item.key)
                        result.orphan_objects_deleted += 1
                        logger.info("Deleted restore point object %s that no restore point owns", item.key)
                for upload in objects.unfinished_uploads():
                    if upload.initiated <= upload_cutoff:
                        objects.abort(upload)
                        result.uploads_aborted += 1
            except Exception:
                result.failed += 1
                logger.warning("Could not sweep restore point bucket %s", bucket.id, exc_info=True)

    def _revoke_stale_job_keys(
        self, result: GarageMaintenanceResult, live_job_names: set[str], expired: Callable[[], bool]
    ) -> None:
        """Revoke Job keys that have expired, or whose Job is over and was missed."""
        cutoff = datetime.now(UTC) - timedelta(seconds=RESTORE_POINT_ORPHAN_MIN_AGE_SECONDS)
        try:
            keys = self.buckets.provider.list_keys()
        except Exception:
            result.failed += 1
            logger.warning("Could not list Garage keys", exc_info=True)
            return
        for key in keys:
            if expired():
                break
            job_name = job_name_of_key(key.get("name") or "")
            if job_name is None:
                continue
            created = _parse_time(key.get("created"))
            finished = job_name not in live_job_names and created is not None and created <= cutoff
            if not key.get("expired") and not finished:
                continue
            try:
                self.buckets.revoke_job_key(key["id"])
                result.keys_revoked += 1
            except Exception:
                result.failed += 1
                logger.warning("Could not revoke Garage key of Job %s", job_name, exc_info=True)
