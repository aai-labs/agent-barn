"""Restore points stored in Garage: capture, restore and delete through the service, against a real Garage.

Kubernetes is a mock. Each test plays the Job's part itself, with the key the API put in
the Job's Secret, so the bucket, the Job key and its revocation are all real.
"""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid7

import pytest
from botocore.exceptions import EndpointConnectionError
from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, has_length, none, not_none
from injector import Module
from kubernetes.client import V1Job, V1JobCondition, V1JobStatus
from sqlmodel import Session, select

from api.domains.agents.models import (
    Agent,
    AgentRestorePoint,
    AgentStatus,
    RestorePointOrigin,
    RestorePointStatus,
    RestorePointStorage,
)
from api.domains.agents.restore_point_job import (
    ENV_ARCHIVE_FORMAT,
    ENV_ARCHIVE_OBJECT,
    ENV_ARCHIVE_SHA256,
    ENV_BACKUP_OBJECT,
    ENV_DEST_OBJECT,
    ENV_MAX_ARCHIVE_BYTES,
    ENV_S3_ACCESS_KEY_ID,
    ENV_S3_BUCKET,
    ENV_S3_ENDPOINT,
    ENV_S3_SECRET_ACCESS_KEY,
    EXIT_RESTORE_FAILED,
    apply_object,
    capture_to_object,
)
from api.domains.restore_points import garage_maintenance
from api.domains.restore_points.buckets import RestorePointBucketRepository, RestorePointStorageUnavailable
from api.domains.restore_points.garage import RestorePointBuckets
from api.domains.restore_points.garage_maintenance import RestorePointGarageMaintenance
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.restore_points.scheduling import ScheduledSnapshotRunner
from api.domains.restore_points.service import (
    AGENT_STORAGE_FULL_DETAIL,
    GARAGE_FULL_DETAIL,
    STORAGE_NOT_CONFIGURED_DETAIL,
    STORAGE_UNAVAILABLE_DETAIL,
)
from api.infrastructure.kubernetes import KubernetesClient
from api.infrastructure.s3.connection import garage_s3_client
from api.infrastructure.s3.provisioner import GarageDiskSpace, GarageProvisioner
from api.infrastructure.s3.restore_points import RestorePointObjects
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.helpers.artifacts import garage_storage
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

_GIB = 1024**3
_BASE = "/api/v1/organizations/{organization_id}/agents"
_ENV = {
    "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
    "LITELLM_BASE_URL": "http://litellm:4000",
    "LITELLM_SECRET_NAME": "litellm",
    "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
    "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
    "API_IMAGE": "registry.example.com/agentbarn-api:test",
    "RESTORE_POINT_STORAGE": "garage",
    "RESTORE_POINT_GARAGE_MIN_FREE_BYTES": "0",
}


class _GarageModule(Module):
    def __init__(self, garage: GarageProvisioner) -> None:
        self.garage = garage

    def configure(self, binder) -> None:
        binder.bind(GarageProvisioner, to=self.garage)


@pytest.fixture(scope="module")
def storage():
    with garage_storage() as fixture:
        yield fixture


def _given(storage, **env):
    garage_env, garage = storage
    return [
        set_env_variable({**_ENV, **garage_env, **env}),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule(), _GarageModule(garage)]),
        prepare_api_server(),
        create_test_client(),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization_with_user_and_access_token(),
        there_is_an_agent(status=AgentStatus.STOPPED),
        _jobs_get_a_uid,
    ]


def _jobs_get_a_uid(context) -> None:
    def created(namespace, job):
        job.metadata.uid = f"uid-{job.metadata.name}"
        return job

    context.injector.get(KubernetesClient).create_job.side_effect = created


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _url(context) -> str:
    return f"{_BASE.format(organization_id=context.organization.id)}/{context.agent.id}/restore-points"


def _volume(root: Path, note: str) -> Path:
    (root / "workspace").mkdir(parents=True, exist_ok=True)
    (root / "workspace" / "notes.md").write_text(note)
    return root


class _RunningJob:
    """The last Job the API created, with the Garage access its Secret gives it."""

    def __init__(self, context) -> None:
        k8s = context.injector.get(KubernetesClient)
        self.k8s = k8s
        self.job: V1Job = k8s.create_job.call_args.args[1]
        secret = k8s.create_secret.call_args.args[1]
        self.access_key = secret.string_data[ENV_S3_ACCESS_KEY_ID]
        self.env = {e.name: e.value for e in self.job.spec.template.spec.containers[0].env}
        self.client: Any = garage_s3_client(
            self.env[ENV_S3_ENDPOINT], self.access_key, secret.string_data[ENV_S3_SECRET_ACCESS_KEY]
        )
        self.bucket = self.env[ENV_S3_BUCKET]

    def capture(self, source: Path, key_env: str = ENV_DEST_OBJECT) -> dict:
        return capture_to_object(
            source, "hermes", self.client, self.bucket, self.env[key_env], int(self.env[ENV_MAX_ARCHIVE_BYTES])
        )

    def succeed(self, manifest: dict | None) -> None:
        self.k8s.get_job.return_value = V1Job(status=V1JobStatus(succeeded=1))
        self.k8s.read_job_logs.return_value = json.dumps(manifest) if manifest else ""


def _rows(context) -> list[AgentRestorePoint]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(AgentRestorePoint)).all())


def _stored_keys(context) -> list[str]:
    buckets = context.injector.get(RestorePointBuckets)
    repository = context.injector.get(RestorePointBucketRepository)
    row = repository.get(context.agent.id, context.agent.organization_id)
    assert row is not None
    return [item.key for item in buckets.objects(repository.credentials(row)).objects()]


def _agents(context) -> list[Agent]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(Agent)).all())


def _ready(context, tmp_path: Path) -> AgentRestorePoint:
    """A restore point captured into Garage and settled."""
    context.client.post(_url(context), json={}, headers=_auth(context))
    job = _RunningJob(context)
    job.succeed(job.capture(_volume(tmp_path / "agent", "kept")))
    context.client.get(_url(context), headers=_auth(context))
    (row,) = _rows(context)
    assert_that(row.status, equal_to(RestorePointStatus.READY))
    return row


def test_a_restore_point_is_captured_into_garage_restored_from_it_and_deleted(storage, tmp_path):
    garage = storage[1]
    with given(_given(storage)) as context:
        k8s = context.injector.get(KubernetesClient)
        source = _volume(tmp_path / "agent", "as captured")

        with when("I capture a restore point and its Job archives the volume"):
            response = context.client.post(_url(context), json={"label": "in garage"}, headers=_auth(context))
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            capture = _RunningJob(context)
            manifest = capture.capture(source)
            capture.succeed(manifest)
            listed = context.client.get(_url(context), headers=_auth(context)).json()["items"]

        with then("it is ready, stored in the Agent's bucket, and no volume was made for it"):
            assert_that(listed[0]["status"], equal_to(RestorePointStatus.READY.value))
            (row,) = _rows(context)
            assert_that(row.storage_backend, equal_to(RestorePointStorage.GARAGE))
            assert_that((row.pvc_name, row.archive_sha256), equal_to((None, manifest["sha256"])))
            assert_that(row.verified_at, not_none())
            assert_that(_stored_keys(context), equal_to([row.object_key]))
            k8s.create_pvc.assert_not_called()

        with then("the capture Job's key was revoked once the Job finished"):
            assert_that(garage.key(capture.access_key), none())

        with when("the volume changes and I restore the restore point"):
            _volume(source, "changed since")
            response = context.client.post(f"{_url(context)}/{row.id}/restore", headers=_auth(context))
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            restore = _RunningJob(context)
            backup_manifest = restore.capture(source, ENV_BACKUP_OBJECT)
            apply_object(
                restore.client,
                restore.bucket,
                restore.env[ENV_ARCHIVE_OBJECT],
                restore.env[ENV_ARCHIVE_FORMAT],
                restore.env[ENV_ARCHIVE_SHA256],
                source,
            )
            restore.succeed(backup_manifest)
            context.client.get(_url(context), headers=_auth(context))

        with then("the volume is back, and the safety copy is a second ready archive"):
            assert_that((source / "workspace" / "notes.md").read_text(), equal_to("as captured"))
            rows = _rows(context)
            assert_that([r.status for r in rows], equal_to([RestorePointStatus.READY] * 2))
            assert_that(sorted(_stored_keys(context)), equal_to(sorted(r.object_key or "" for r in rows)))
            assert_that(garage.key(restore.access_key), none())

        with when("I delete the restored restore point"):
            response = context.client.delete(f"{_url(context)}/{row.id}", headers=_auth(context))

        with then("its archive is gone from Garage and the safety copy is kept"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            (kept,) = _rows(context)
            assert_that(_stored_keys(context), equal_to([kept.object_key]))


def test_a_capture_that_left_no_log_is_settled_from_the_object_itself(storage, tmp_path):
    with given(_given(storage)) as context:
        context.client.post(_url(context), json={}, headers=_auth(context))
        job = _RunningJob(context)
        manifest = job.capture(_volume(tmp_path / "agent", "kept"))

        with when("the Job succeeds but its log can no longer be read"):
            job.succeed(None)
            context.client.get(_url(context), headers=_auth(context))

        with then("the archive's size is read from Garage, with no checksum to vouch for it"):
            (row,) = _rows(context)
            assert_that(row.status, equal_to(RestorePointStatus.READY))
            assert_that((row.archive_bytes, row.archive_sha256), equal_to((manifest["bytes"], None)))


def test_a_capture_whose_archive_never_arrived_fails(storage):
    with given(_given(storage)) as context:
        context.client.post(_url(context), json={}, headers=_auth(context))

        with when("the Job reports success without having stored anything"):
            _RunningJob(context).succeed(None)
            context.client.get(_url(context), headers=_auth(context))

        with then("the restore point fails instead of pointing at nothing"):
            (row,) = _rows(context)
            assert_that(row.status, equal_to(RestorePointStatus.FAILED))
            assert_that(row.failure_reason or "", contains_string("not stored"))


def test_an_agent_at_its_storage_limit_gets_no_new_restore_point(storage):
    with given(_given(storage, RESTORE_POINT_MAX_BYTES_PER_AGENT=str(1024**3))) as context:
        with Session(context.postgres_delegate.engine) as session:
            session.add(
                AgentRestorePoint(
                    agent_id=context.agent.id,
                    status=RestorePointStatus.READY,
                    agent_type=context.agent.agent_type,
                    storage_backend=RestorePointStorage.GARAGE,
                    object_key="old/archive.tar.zst",
                    archive_bytes=1024**3,
                    config_manifest={},
                )
            )
            session.commit()
        k8s = context.injector.get(KubernetesClient)

        with when("I capture a restore point"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is refused before anything is created"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], equal_to(AGENT_STORAGE_FULL_DETAIL))
            assert_that(_rows(context), has_length(1))
            k8s.create_job.assert_not_called()


def test_restore_points_in_garage_need_garage_configured(storage):
    with given(_given(storage, ARTIFACT_S3_ENDPOINT_URL="")) as context:
        with when("I capture a restore point"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is refused, saying Garage is missing"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], equal_to(STORAGE_NOT_CONFIGURED_DETAIL))
            assert_that(_rows(context), has_length(0))


def _maintenance(context, live_job_names: set[str] | None):
    """One pass that sees only this Agent's Job keys. Parallel test workers share one Garage, and
    a sweep of every key in it would revoke those of captures running in other tests."""
    maintenance = context.injector.get(RestorePointGarageMaintenance)
    buckets = maintenance.buckets
    bucket = maintenance.bucket_repository.get(context.agent.id, context.agent.organization_id)
    assert bucket is not None
    own = {access_key for access_key, _ in buckets.job_keys(bucket)}
    keys = [key for key in buckets.provider.list_keys() if key["id"] in own]
    with patch.object(buckets.provider, "list_keys", return_value=keys):
        return maintenance.run(live_job_names, lambda: False)


def test_reconciliation_fails_a_ready_restore_point_whose_archive_is_gone_and_vouches_for_the_rest(storage, tmp_path):
    with given(_given(storage)) as context:
        context.client.post(_url(context), json={}, headers=_auth(context))
        job = _RunningJob(context)
        job.succeed(job.capture(_volume(tmp_path / "agent", "kept")))
        context.client.get(_url(context), headers=_auth(context))
        (kept,) = _rows(context)
        with Session(context.postgres_delegate.engine) as session:
            session.add(
                AgentRestorePoint(
                    agent_id=context.agent.id,
                    status=RestorePointStatus.READY,
                    agent_type=context.agent.agent_type,
                    storage_backend=RestorePointStorage.GARAGE,
                    object_key="gone/archive.tar.zst",
                    config_manifest={},
                )
            )
            session.commit()

        with when("reconciliation checks the archives"):
            result = _maintenance(context, set())

        with then("only the restore point without an archive fails"):
            statuses = {row.object_key: row.status for row in _rows(context)}
            assert_that(
                statuses,
                equal_to(
                    {kept.object_key: RestorePointStatus.READY, "gone/archive.tar.zst": RestorePointStatus.FAILED}
                ),
            )
            assert_that(result.archives_missing, equal_to(1))


def test_reconciliation_removes_archives_and_job_keys_nothing_owns(storage, tmp_path):
    garage = storage[1]
    with given(_given(storage)) as context:
        context.client.post(_url(context), json={}, headers=_auth(context))
        running = _RunningJob(context)
        running.client.put_object(Bucket=running.bucket, Key=f"{uuid7()}/archive.tar.zst", Body=b"left behind")
        buckets = context.injector.get(RestorePointBuckets)
        repository = context.injector.get(RestorePointBucketRepository)
        bucket = repository.get(context.agent.id, context.agent.organization_id)
        assert bucket is not None
        stale = buckets.issue_job_key(bucket, "rp-cap-finished", timedelta(minutes=30))

        with when("reconciliation sweeps, with only the running capture's Job still live"):
            with patch.object(garage_maintenance, "RESTORE_POINT_ORPHAN_MIN_AGE_SECONDS", -60):
                result = _maintenance(context, {running.job.metadata.name})

        with then("the stray archive and the finished Job's key are gone; the running Job keeps its key"):
            assert_that(_stored_keys(context), equal_to([]))
            assert_that(garage.key(stale.access_key), none())
            assert_that(garage.key(running.access_key), not_none())
            assert_that((result.orphan_objects_deleted, result.keys_revoked), equal_to((1, 1)))


def test_a_restore_point_listed_while_its_job_is_being_created_keeps_its_key(storage, tmp_path):
    garage = storage[1]
    with given(_given(storage)) as context:
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = None
        created = k8s.create_job.side_effect

        def listed_first(namespace, job):
            assert_that(context.client.get(_url(context), headers=_auth(context)).status_code, equal_to(200))
            return created(namespace, job)

        k8s.create_job.side_effect = listed_first

        with when("another page lists the restore points after the key is issued but before the Job exists"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("the capture goes ahead with a key that works"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            job = _RunningJob(context)
            assert_that(garage.key(job.access_key), not_none())
            job.succeed(job.capture(_volume(tmp_path / "agent", "kept")))
            context.client.get(_url(context), headers=_auth(context))
            (row,) = _rows(context)
            assert_that(row.status, equal_to(RestorePointStatus.READY))


def test_a_restore_point_that_would_eat_into_garages_reserve_is_refused(storage):
    with given(_given(storage, RESTORE_POINT_GARAGE_MIN_FREE_BYTES=str(10**18))) as context:
        with when("I capture a restore point"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is refused before anything is created"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], equal_to(GARAGE_FULL_DETAIL))
            assert_that(_rows(context), has_length(0))
            context.injector.get(KubernetesClient).create_job.assert_not_called()


def test_a_capture_while_garage_is_unreachable_asks_to_try_again(storage):
    garage = storage[1]
    with given(_given(storage)) as context:
        with when("I capture a restore point and Garage does not answer"):
            with patch.object(garage, "disk_space", side_effect=OSError("Garage is down")):
                response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is refused as temporary, before anything is created"):
            assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            assert_that(response.json()["detail"], equal_to(STORAGE_UNAVAILABLE_DETAIL))
            assert_that(_rows(context), has_length(0))


def test_first_captures_running_together_never_get_more_than_garage_has_free(storage):
    garage = storage[1]
    with given(_given(storage)) as context:
        there_is_an_agent(name="Second", status=AgentStatus.STOPPED)(context)
        agents = [row.id for row in _agents(context)]

        with when("two Agents with no archive yet are captured at the same time"):
            with patch.object(garage, "disk_space", return_value=GarageDiskSpace(100 * _GIB, 500 * _GIB)):
                for agent_id in agents:
                    url = f"{_BASE.format(organization_id=context.organization.id)}/{agent_id}/restore-points"
                    response = context.client.post(url, json={}, headers=_auth(context))
                    assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))

        with then("the second may use half of what the first left, so they never add up to more than is free"):
            jobs = [call.args[1] for call in context.injector.get(KubernetesClient).create_job.call_args_list]
            budgets = [
                int(next(e.value for e in job.spec.template.spec.containers[0].env if e.name == ENV_MAX_ARCHIVE_BYTES))
                for job in jobs
            ]
            assert_that(budgets, equal_to([50 * _GIB, 25 * _GIB]))
            assert_that(sorted(budgets), equal_to(sorted(row.archive_reserved_bytes or 0 for row in _rows(context))))


def test_deleting_while_garage_is_unreachable_keeps_the_restore_point_to_delete_later(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _ready(context, tmp_path)

        with when("I delete it and Garage does not answer"):
            down = EndpointConnectionError(endpoint_url="http://garage:3900")
            with patch.object(RestorePointObjects, "delete", side_effect=down):
                response = context.client.delete(f"{_url(context)}/{row.id}", headers=_auth(context))

        with then("it asks to try again, and the restore point is still there"):
            assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            assert_that(response.json()["detail"], equal_to(STORAGE_UNAVAILABLE_DETAIL))
            assert_that([r.status for r in _rows(context)], equal_to([RestorePointStatus.READY]))

        with then("deleting it once Garage is back works"):
            response = context.client.delete(f"{_url(context)}/{row.id}", headers=_auth(context))
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(_stored_keys(context), equal_to([]))


def test_a_capture_whose_first_try_failed_keeps_its_key_for_the_second(storage, tmp_path):
    garage = storage[1]
    with given(_given(storage)) as context:
        k8s = context.injector.get(KubernetesClient)
        context.client.post(_url(context), json={}, headers=_auth(context))
        job = _RunningJob(context)

        with when("the first try has failed and I read the restore point while the second starts"):
            k8s.get_job.return_value = V1Job(status=V1JobStatus(failed=1, active=1))
            k8s.read_job_logs.return_value = "Could not connect to the endpoint URL"
            listed = context.client.get(_url(context), headers=_auth(context)).json()["items"]

        with then("it is still being captured and the Job keeps its key"):
            assert_that(listed[0]["status"], equal_to(RestorePointStatus.CAPTURING.value))
            assert_that(garage.key(job.access_key), not_none())

        with when("the second try stores the archive"):
            job.succeed(job.capture(_volume(tmp_path / "agent", "second try")))
            context.client.get(_url(context), headers=_auth(context))

        with then("the restore point is ready and the key is revoked"):
            (row,) = _rows(context)
            assert_that(row.status, equal_to(RestorePointStatus.READY))
            assert_that(_stored_keys(context), equal_to([row.object_key]))
            assert_that(garage.key(job.access_key), none())


def test_a_restore_that_fails_after_its_safety_copy_keeps_both_archives_and_counts_them(storage, tmp_path):
    with given(_given(storage)) as context:
        target = _ready(context, tmp_path)
        k8s = context.injector.get(KubernetesClient)
        context.client.post(f"{_url(context)}/{target.id}/restore", headers=_auth(context))
        restore = _RunningJob(context)
        backup_manifest = restore.capture(_volume(tmp_path / "agent", "before the restore"), ENV_BACKUP_OBJECT)

        with when("the extraction fails after the safety copy was stored"):
            k8s.get_job.return_value = V1Job(
                metadata=restore.job.metadata,
                spec=restore.job.spec,
                status=V1JobStatus(failed=1, conditions=[V1JobCondition(type="Failed", status="True")]),
            )
            k8s.get_pod_name_for_job.return_value = "rp-res-pod"
            k8s.get_job_exit_code.return_value = EXIT_RESTORE_FAILED
            k8s.read_job_logs.return_value = f"{json.dumps(backup_manifest)}\nrestore failed: corrupt archive"
            context.client.get(_url(context), headers=_auth(context))

        with then("the safety copy is ready to go back to, with its checksum, and the target keeps its archive"):
            rows = {row.origin: row for row in _rows(context)}
            safety, failed = rows[RestorePointOrigin.PRE_RESTORE], rows[RestorePointOrigin.MANUAL]
            assert_that(
                (safety.status, safety.archive_sha256), equal_to((RestorePointStatus.READY, backup_manifest["sha256"]))
            )
            assert_that(failed.status, equal_to(RestorePointStatus.FAILED))
            assert_that(
                sorted(_stored_keys(context)), equal_to(sorted([safety.object_key or "", failed.object_key or ""]))
            )

        with then("both count against the Agent's storage limit"):
            stored = context.injector.get(RestorePointRepository).garage_stored_bytes(context.agent.id)
            assert_that(stored, equal_to((safety.archive_bytes or 0) + (failed.archive_bytes or 0)))


def test_an_archive_nothing_owns_yet_is_left_until_it_is_old_enough(storage):
    with given(_given(storage)) as context:
        context.client.post(_url(context), json={}, headers=_auth(context))
        running = _RunningJob(context)
        stray = f"{uuid7()}/archive.tar.zst"
        running.client.put_object(Bucket=running.bucket, Key=stray, Body=b"just stored")

        with when("reconciliation sweeps moments after it was stored"):
            result = _maintenance(context, {running.job.metadata.name})

        with then("it is kept: its restore point may not be recorded yet"):
            assert_that(result.orphan_objects_deleted, equal_to(0))
            assert_that(_stored_keys(context), equal_to([stray]))


@pytest.mark.parametrize(
    ("origin", "archive_bytes", "kept"),
    [
        (RestorePointOrigin.MANUAL, None, False),
        (RestorePointOrigin.MANUAL, 11, True),
        (RestorePointOrigin.PRE_RESTORE, None, True),
    ],
)
def test_a_failed_restore_points_archive_is_swept_only_when_it_never_owned_one(storage, origin, archive_bytes, kept):
    with given(_given(storage)) as context:
        context.client.post(_url(context), json={}, headers=_auth(context))
        running = _RunningJob(context)
        failed_id = uuid7()
        key = f"{failed_id}/archive.tar.zst"
        running.client.put_object(Bucket=running.bucket, Key=key, Body=b"left behind")
        with Session(context.postgres_delegate.engine) as session:
            session.add(
                AgentRestorePoint(
                    id=failed_id,
                    agent_id=context.agent.id,
                    status=RestorePointStatus.FAILED,
                    origin=origin,
                    agent_type=context.agent.agent_type,
                    storage_backend=RestorePointStorage.GARAGE,
                    object_key=key,
                    archive_bytes=archive_bytes,
                    config_manifest={},
                )
            )
            session.commit()

        with when("reconciliation sweeps"):
            with patch.object(garage_maintenance, "RESTORE_POINT_ORPHAN_MIN_AGE_SECONDS", -60):
                _maintenance(context, {running.job.metadata.name})

        with then("only what a failed capture left behind is deleted"):
            assert_that(_stored_keys(context), equal_to([key] if kept else []))


def _three_running_agents(context) -> None:
    for name in ("One", "Two", "Three"):
        there_is_an_agent(name=name, status=AgentStatus.RUNNING)(context)
    context.injector.get(KubernetesClient).get_pod_name_for_deployment.return_value = "agent-pod"


def test_scheduled_snapshots_without_room_are_counted_as_skipped_not_failed(storage):
    with given(_given(storage, RESTORE_POINT_GARAGE_MIN_FREE_BYTES=str(10**18))) as context:
        _three_running_agents(context)

        with when("the schedule runs while Garage has no room"):
            result = context.injector.get(ScheduledSnapshotRunner).run_once()

        with then("every due Agent is skipped for storage"):
            assert_that((result.started, result.skipped_storage, result.failed), equal_to((0, 3, 0)))


def test_the_schedule_stops_at_the_first_agent_when_garage_does_not_answer(storage):
    garage = storage[1]
    with given(_given(storage)) as context:
        _three_running_agents(context)

        with when("the schedule runs while Garage is down"):
            with patch.object(garage, "disk_space", side_effect=OSError("Garage is down")):
                result = context.injector.get(ScheduledSnapshotRunner).run_once()

        with then("it does not wait out Garage's timeout once per Agent"):
            assert_that((result.started, result.skipped_storage, result.failed), equal_to((0, 1, 0)))


def test_one_agents_broken_bucket_does_not_hold_back_the_other_agents_snapshots(storage):
    with given(_given(storage, RESTORE_POINT_SCHEDULE_MAX_CONCURRENT="5")) as context:
        _three_running_agents(context)
        buckets = context.injector.get(RestorePointBuckets)
        ready = buckets.ready
        broken: list = []

        def first_agent_broken(agent_id, organization_id):
            broken.append(agent_id) if not broken else None
            if agent_id == broken[0]:
                raise RestorePointStorageUnavailable("This bucket is broken")
            return ready(agent_id, organization_id)

        with when("the schedule reaches the Agent whose bucket is broken first"):
            with patch.object(buckets, "ready", side_effect=first_agent_broken):
                result = context.injector.get(ScheduledSnapshotRunner).run_once()

        with then("the others still get their snapshots"):
            assert_that((result.started, result.skipped_storage, result.failed), equal_to((2, 1, 0)))
