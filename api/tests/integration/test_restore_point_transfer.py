"""Moving restore points from their volumes into Garage, through the service, against a real Garage.

Kubernetes is a mock. Each test plays the transfer Job's part itself, with the key the API
put in the Job's Secret, so the bucket, the copy and the key's revocation are all real.
"""

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_length, less_than_or_equal_to, none, not_none
from injector import Module
from kubernetes.client import V1Job, V1JobCondition, V1JobStatus
from sqlmodel import Session, col, select

from api.domains.agents.models import (
    Agent,
    AgentRestorePoint,
    AgentStatus,
    RestorePointOrigin,
    RestorePointStatus,
    RestorePointStorage,
    StorageMoveStep,
)
from api.domains.agents.restore_point_job import (
    ARCHIVE_NAME,
    ENV_ARCHIVE_OBJECT,
    ENV_DEST_OBJECT,
    ENV_MAX_ARCHIVE_BYTES,
    ENV_S3_ACCESS_KEY_ID,
    ENV_S3_BUCKET,
    ENV_S3_ENDPOINT,
    ENV_S3_SECRET_ACCESS_KEY,
    transfer_to_object,
)
from api.domains.restore_points.buckets import RestorePointBucketRepository
from api.domains.restore_points.garage import RestorePointBuckets, transferred_object_key
from api.domains.restore_points.garage_maintenance import RestorePointGarageMaintenance
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.restore_points.service import (
    MOVING_DETAIL,
    TRANSFER_NOT_CONFIRMED_DETAIL,
    TRANSFER_SIZE_DETAIL,
    RestorePointService,
    TransferOutcome,
)
from api.domains.restore_points.transfer import RestorePointTransfers
from api.infrastructure.kubernetes import KubernetesClient
from api.infrastructure.s3.connection import garage_s3_client
from api.infrastructure.s3.provisioner import GarageDiskSpace, GarageProvisioner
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
    "RESTORE_POINT_TRANSFER_ENABLED": "true",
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
        _cluster_starts_jobs,
    ]


def _cluster_starts_jobs(context) -> None:
    k8s = context.injector.get(KubernetesClient)

    def created(namespace, job):
        job.metadata.uid = f"uid-{job.metadata.name}"
        return job

    k8s.create_job.side_effect = created
    k8s.get_job.return_value = None
    k8s.list_jobs.return_value = []
    k8s.list_pvcs.side_effect = lambda namespace, selector="": [
        SimpleNamespace(metadata=SimpleNamespace(name=row.pvc_name)) for row in _rows(context) if row.pvc_name
    ]


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _url(context) -> str:
    return f"{_BASE.format(organization_id=context.organization.id)}/{context.agent.id}/restore-points"


def _on_volume(context, archive_dir: Path | None = None, **fields) -> AgentRestorePoint:
    """A restore point captured onto its own volume, with that volume's archive in `archive_dir`."""
    archive = gzip.compress(b"the agent's files")
    if archive_dir is not None:
        archive_dir.mkdir(parents=True, exist_ok=True)
        (archive_dir / ARCHIVE_NAME).write_bytes(archive)
    restore_point_id = uuid4()
    values: dict[str, Any] = {
        "id": restore_point_id,
        "agent_id": context.agent.id,
        "status": RestorePointStatus.READY,
        "origin": RestorePointOrigin.MANUAL,
        "agent_type": context.agent.agent_type,
        "storage_backend": RestorePointStorage.PVC,
        "pvc_name": f"restore-point-{restore_point_id}",
        "archive_bytes": len(archive),
        "config_manifest": {},
    }
    values.update(fields)
    with Session(context.postgres_delegate.engine) as session:
        row = AgentRestorePoint(**values)
        session.add(row)
        session.commit()
        session.refresh(row)
        return row


def _rows(context) -> list[AgentRestorePoint]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(AgentRestorePoint).order_by(col(AgentRestorePoint.created_at))).all())


def _row(context, restore_point_id) -> AgentRestorePoint:
    with Session(context.postgres_delegate.engine) as session:
        row = session.get(AgentRestorePoint, restore_point_id)
        assert row is not None
        return row


def _update(context, restore_point_id, **fields) -> None:
    with Session(context.postgres_delegate.engine) as session:
        row = session.get(AgentRestorePoint, restore_point_id)
        assert row is not None
        for name, value in fields.items():
            setattr(row, name, value)
        session.add(row)
        session.commit()


def _stored_keys(context) -> list[str]:
    buckets = context.injector.get(RestorePointBuckets)
    repository = context.injector.get(RestorePointBucketRepository)
    bucket = repository.get(context.agent.id, context.agent.organization_id)
    if bucket is None:
        return []
    return [item.key for item in buckets.objects(repository.credentials(bucket)).objects()]


class _TransferJob:
    """The last transfer Job the API created, with the Garage access its Secret gives it."""

    def __init__(self, context) -> None:
        self.k8s = context.injector.get(KubernetesClient)
        self.job: V1Job = self.k8s.create_job.call_args.args[1]
        secret = self.k8s.create_secret.call_args.args[1]
        self.access_key = secret.string_data[ENV_S3_ACCESS_KEY_ID]
        self.env = {e.name: e.value for e in self.job.spec.template.spec.containers[0].env}
        self.client: Any = garage_s3_client(
            self.env[ENV_S3_ENDPOINT], self.access_key, secret.string_data[ENV_S3_SECRET_ACCESS_KEY]
        )

    def copy(self, archive_dir: Path) -> dict:
        return transfer_to_object(
            archive_dir,
            self.client,
            self.env[ENV_S3_BUCKET],
            self.env[ENV_DEST_OBJECT],
            int(self.env[ENV_MAX_ARCHIVE_BYTES]),
        )

    def succeed(self, manifest: dict) -> None:
        self.k8s.get_job.return_value = V1Job(status=V1JobStatus(succeeded=1))
        self.k8s.read_job_logs.return_value = json.dumps(manifest)

    def fail(self) -> None:
        self.k8s.get_job.return_value = V1Job(
            status=V1JobStatus(failed=1, conditions=[V1JobCondition(type="Failed", status="True")])
        )
        self.k8s.read_job_logs.return_value = ""


def _pass(context):
    return context.injector.get(RestorePointTransfers).run()


def test_a_restore_point_is_moved_off_its_volume_and_stays_usable_throughout(storage, tmp_path):
    garage = storage[1]
    with given(_given(storage)) as context:
        archive_dir = tmp_path / "volume"
        row = _on_volume(context, archive_dir)

        with when("a transfer pass runs"):
            started = _pass(context)

        with then("a transfer Job is started for it and the row names that Job"):
            assert_that(started.started, equal_to(1))
            job = _TransferJob(context)
            moving = _row(context, row.id)
            assert_that(moving.transfer_job_name, equal_to(job.job.metadata.name))
            assert_that(moving.transfer_attempted_at, not_none())

        with when("someone restores or deletes it while it moves"):
            restored = context.client.post(f"{_url(context)}/{row.id}/restore", headers=_auth(context))
            deleted = context.client.delete(f"{_url(context)}/{row.id}", headers=_auth(context))

        with then("both are refused with a note to try again shortly"):
            for response in (restored, deleted):
                assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
                assert_that(response.json()["detail"], equal_to(MOVING_DETAIL))

        with when("the Job copies the archive and the next pass settles it"):
            manifest = job.copy(archive_dir)
            job.succeed(manifest)
            settled = _pass(context)

        with then("the row reads from Garage, keeps its old volume for now, and the Job's key is revoked"):
            assert_that(settled.moved, equal_to(1))
            moved = _row(context, row.id)
            assert_that(moved.storage_backend, equal_to(RestorePointStorage.GARAGE))
            assert_that(moved.object_key, equal_to(transferred_object_key(row.id)))
            assert_that(moved.archive_sha256, equal_to(manifest["sha256"]))
            assert_that((moved.pvc_name, moved.transfer_job_name), equal_to((row.pvc_name, None)))
            assert_that(moved.transferred_at, not_none())
            assert_that(_stored_keys(context), equal_to([moved.object_key]))
            assert_that(garage.key(job.access_key), none())


def test_a_failed_transfer_leaves_the_restore_point_on_its_volume_and_waits_before_trying_again(storage, tmp_path):
    with given(_given(storage)) as context:
        archive_dir = tmp_path / "volume"
        row = _on_volume(context, archive_dir)
        _pass(context)
        job = _TransferJob(context)
        job.client.put_object(Bucket=job.env[ENV_S3_BUCKET], Key=job.env[ENV_DEST_OBJECT], Body=b"half")

        with when("the Job fails"):
            job.fail()
            result = _pass(context)

        with then("the row stays on its volume, the attempt counts and the partial copy is gone"):
            assert_that(result.failed, equal_to(1))
            failed = _row(context, row.id)
            assert_that(failed.storage_backend, equal_to(RestorePointStorage.PVC))
            assert_that((failed.transfer_job_name, failed.transfer_attempts), equal_to((None, 1)))
            assert_that(failed.transfer_error, not_none())
            assert_that(_stored_keys(context), equal_to([]))

        with then("the next pass leaves it alone while it backs off"):
            assert_that(_pass(context).started, equal_to(0))


def test_a_restore_point_past_its_last_attempt_is_left_and_reported(storage, tmp_path):
    with given(_given(storage, RESTORE_POINT_TRANSFER_MAX_ATTEMPTS="2")) as context:
        _on_volume(context, tmp_path / "volume", transfer_attempts=2)

        with when("a transfer pass runs"):
            result = _pass(context)

        with then("nothing starts and the stopped move is counted"):
            assert_that((result.started, result.given_up), equal_to((0, 1)))
            health = context.injector.get(RestorePointService).storage_health()
            assert_that((health.on_volumes, health.transfers_stopped), equal_to((1, 1)))


def test_the_old_volume_goes_after_the_grace_period(storage, tmp_path):
    with given(_given(storage)) as context:
        archive_dir = tmp_path / "volume"
        row = _on_volume(context, archive_dir)
        _pass(context)
        job = _TransferJob(context)
        job.succeed(job.copy(archive_dir))
        _pass(context)
        k8s = context.injector.get(KubernetesClient)

        with when("a pass runs within the grace period"):
            _pass(context)

        with then("the volume is kept"):
            k8s.delete_pvc.assert_not_called()

        with when("the move is older than the grace period"):
            _update(context, row.id, transferred_at=datetime.now(UTC) - timedelta(days=8))
            result = _pass(context)

        with then("the volume is deleted and the row records when"):
            assert_that(result.volumes_released, equal_to(1))
            k8s.delete_pvc.assert_called_with(
                row.pvc_name, context.injector.get(RestorePointService).config.k8s_namespace
            )
            released = _row(context, row.id)
            assert_that((released.pvc_name, released.pvc_released_at is not None), equal_to((None, True)))


def test_returning_moved_restore_points_to_their_volumes_and_deleting_one_removes_its_copy(storage, tmp_path):
    with given(_given(storage)) as context:
        archive_dir = tmp_path / "volume"
        row = _on_volume(context, archive_dir)
        _pass(context)
        job = _TransferJob(context)
        job.succeed(job.copy(archive_dir))
        _pass(context)

        with when("an operator moves the restore points back during the grace period"):
            returned = context.injector.get(RestorePointRepository).return_moved_to_volumes({row.pvc_name})

        with then("the row reads from its volume again"):
            assert_that(returned, equal_to((1, 0)))
            back = _row(context, row.id)
            assert_that((back.storage_backend, back.pvc_name), equal_to((RestorePointStorage.PVC, row.pvc_name)))
            assert_that(back.transferred_at, none())

        with when("the restore point is deleted"):
            response = context.client.delete(f"{_url(context)}/{row.id}", headers=_auth(context))

        with then("its copy in Garage goes with it"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(_stored_keys(context), equal_to([]))


def test_retention_passes_over_a_restore_point_while_it_moves(storage, tmp_path):
    with given(_given(storage, RESTORE_POINT_SCHEDULED_MAX_PER_AGENT="1")) as context:
        oldest = _on_volume(context, tmp_path / "volume", origin=RestorePointOrigin.SCHEDULED)
        _on_volume(context, origin=RestorePointOrigin.SCHEDULED)
        _pass(context)
        assert_that(_row(context, oldest.id).transfer_job_name, not_none())

        with when("retention runs with one scheduled snapshot too many"):
            context.injector.get(RestorePointService).trim_over_retention()

        with then("the moving one is kept for now"):
            assert_that(_row(context, oldest.id).status, equal_to(RestorePointStatus.READY))


def test_candidates_are_what_a_person_or_an_update_relies_on_first_then_the_oldest(storage):
    with given(_given(storage)) as context:
        now = datetime.now(UTC)
        scheduled_old = _on_volume(context, origin=RestorePointOrigin.SCHEDULED, created_at=now - timedelta(days=3))
        scheduled_new = _on_volume(context, origin=RestorePointOrigin.SCHEDULED, created_at=now - timedelta(days=1))
        pre_upgrade = _on_volume(context, origin=RestorePointOrigin.PRE_UPGRADE, created_at=now)
        manual = _on_volume(context, created_at=now - timedelta(hours=1))
        failed_target = _on_volume(
            context,
            status=RestorePointStatus.FAILED,
            origin=RestorePointOrigin.SCHEDULED,
            created_at=now - timedelta(days=2),
        )
        # None of these move: a failed capture has no archive, a restore point already in Garage,
        # one in progress, one past its attempts and one already moving.
        _on_volume(context, status=RestorePointStatus.FAILED, archive_bytes=None)
        _on_volume(context, storage_backend=RestorePointStorage.GARAGE, pvc_name=None, object_key="x/archive")
        _on_volume(context, status=RestorePointStatus.CAPTURING)
        _on_volume(context, transfer_attempts=5)
        _on_volume(context, transfer_job_name="rp-mv-elsewhere")

        with when("the candidates are listed"):
            candidates = context.injector.get(RestorePointRepository).find_transfer_candidates(max_attempts=5)

        with then("manual first, then the update backup, then the rest oldest first"):
            assert_that(
                [row.id for row in candidates],
                equal_to([manual.id, pre_upgrade.id, scheduled_old.id, failed_target.id, scheduled_new.id]),
            )


def test_a_deleted_agents_restore_points_are_not_moved(storage):
    with given(_given(storage)) as context:
        _on_volume(context)
        with Session(context.postgres_delegate.engine) as session:
            agent = session.get(Agent, context.agent.id)
            assert agent is not None
            agent.deleted_at = datetime.now(UTC)
            session.add(agent)
            session.commit()

        with then("there is nothing to move"):
            candidates = context.injector.get(RestorePointRepository).find_transfer_candidates(max_attempts=5)
            assert_that(candidates, has_length(0))


def test_an_agent_in_a_storage_move_keeps_its_restore_points_where_they_are(storage):
    with given(_given(storage)) as context:
        row = _on_volume(context, origin=RestorePointOrigin.PRE_STORAGE_MOVE)
        with Session(context.postgres_delegate.engine) as session:
            agent = session.get(Agent, context.agent.id)
            assert agent is not None
            # The move restores from its backup next, and a moving backup would be refused.
            agent.storage_move_step = StorageMoveStep.REPLACING
            session.add(agent)
            session.commit()

        with when("a transfer pass runs"):
            _pass(context)

        with then("the move's backup stays on its volume, untouched"):
            moved = _row(context, row.id)
            assert_that(moved.storage_backend, equal_to(RestorePointStorage.PVC))
            assert_that(moved.transfer_attempted_at, none())
            context.injector.get(KubernetesClient).create_job.assert_not_called()


def test_captures_and_transfers_running_together_never_get_more_than_garage_has_free(storage):
    garage = storage[1]
    with given(_given(storage)) as context:
        # A failed restore's archive, so it doesn't count as the size of the Agent's last one.
        _on_volume(
            context, archive_bytes=70 * _GIB, transfer_job_name="rp-mv-running", status=RestorePointStatus.FAILED
        )
        with patch.object(garage, "disk_space", return_value=GarageDiskSpace(100 * _GIB, 500 * _GIB)):
            with when("a restore point is captured while another is being moved into Garage"):
                response = context.client.post(_url(context), json={}, headers=_auth(context))

            with then("the capture may write no more than what the transfer leaves free"):
                assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
                granted = next(row.archive_reserved_bytes for row in _rows(context) if row.archive_reserved_bytes)
                assert_that(granted, less_than_or_equal_to(30 * _GIB))

            with then("the next transfer counts both"):
                in_flight = context.injector.get(RestorePointService).transfer_in_flight_bytes()
                assert_that(in_flight, equal_to(70 * _GIB + granted))


# --- an archive is never lost -----------------------------------------------


def _moved(context, archive_dir: Path, *, days_ago: int = 0) -> AgentRestorePoint:
    """A restore point moved into Garage `days_ago`, its copy real, still holding its volume."""
    row = _on_volume(context, archive_dir)
    _pass(context)
    job = _TransferJob(context)
    job.succeed(job.copy(archive_dir))
    _pass(context)
    if days_ago:
        _update(context, row.id, transferred_at=datetime.now(UTC) - timedelta(days=days_ago))
    moved = _row(context, row.id)
    assert moved.storage_backend == RestorePointStorage.GARAGE
    return moved


def _objects(context):
    repository = context.injector.get(RestorePointBucketRepository)
    bucket = repository.get(context.agent.id, context.agent.organization_id)
    assert bucket is not None
    return context.injector.get(RestorePointBuckets).objects(repository.credentials(bucket))


def _k8s(context) -> Any:
    return context.injector.get(KubernetesClient)


def _update_agent(context, **fields) -> None:
    with Session(context.postgres_delegate.engine) as session:
        agent = session.get(Agent, context.agent.id)
        assert agent is not None
        for name, value in fields.items():
            setattr(agent, name, value)
        session.add(agent)
        session.commit()


@pytest.mark.parametrize("seen", ["job_gone", "job_failed", "job_succeeded"])
def test_a_pass_that_read_the_row_before_another_settled_it_deletes_nothing(storage, tmp_path, seen):
    with given(_given(storage)) as context:
        archive_dir = tmp_path / "volume"
        row = _on_volume(context, archive_dir)
        _pass(context)
        _update(context, row.id, transfer_attempted_at=datetime.now(UTC) - timedelta(minutes=5))
        stale = _row(context, row.id)
        job = _TransferJob(context)
        manifest = job.copy(archive_dir)
        job.succeed(manifest)
        assert_that(_pass(context).moved, equal_to(1))

        with when("the slower pass settles what it read"):
            if seen == "job_gone":
                _k8s(context).get_job.return_value = None
            elif seen == "job_failed":
                job.fail()
            outcome = context.injector.get(RestorePointService).settle_transfer(stale)

        with then("it changes nothing and the archive is still in Garage"):
            assert_that(outcome, equal_to(TransferOutcome.SETTLED_ELSEWHERE))
            after = _row(context, row.id)
            assert_that((after.storage_backend, after.transfer_attempts), equal_to((RestorePointStorage.GARAGE, 0)))
            assert_that(_stored_keys(context), equal_to([transferred_object_key(row.id)]))


@pytest.mark.parametrize("damage", ["missing", "truncated"])
def test_the_old_volume_is_never_deleted_when_garage_does_not_hold_the_whole_archive(storage, tmp_path, damage):
    with given(_given(storage)) as context:
        row = _moved(context, tmp_path / "volume", days_ago=8)
        objects = _objects(context)
        objects.delete(row.object_key)
        if damage == "truncated":
            objects.client.put_object(Bucket=objects.bucket, Key=row.object_key, Body=b"half")

        with when("its grace period is over"):
            result = _pass(context)

        with then("the volume stays and the restore point reads from it again, to be moved later"):
            _k8s(context).delete_pvc.assert_not_called()
            assert_that(result.volumes_released, equal_to(0))
            back = _row(context, row.id)
            assert_that(
                (back.status, back.storage_backend, back.pvc_name, back.transferred_at, back.transfer_attempts),
                equal_to((RestorePointStatus.READY, RestorePointStorage.PVC, row.pvc_name, None, 1)),
            )
            assert_that(back.transfer_error, not_none())


def test_the_old_volume_is_kept_while_garage_cannot_be_asked(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _moved(context, tmp_path / "volume", days_ago=8)

        with when("the grace period is over and Garage does not answer"):
            with patch.object(RestorePointBuckets, "objects", side_effect=ConnectionError("no route")):
                result = _pass(context)

        with then("nothing is deleted or changed, and the pass reports an error"):
            _k8s(context).delete_pvc.assert_not_called()
            assert_that((result.errors, result.volumes_released), equal_to((1, 0)))
            kept = _row(context, row.id)
            assert_that((kept.storage_backend, kept.pvc_name), equal_to((RestorePointStorage.GARAGE, row.pvc_name)))


def test_maintenance_sends_a_moved_restore_point_back_to_its_volume_when_its_copy_is_lost(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _moved(context, tmp_path / "volume")
        _objects(context).delete(row.object_key)

        with when("maintenance checks the archives"):
            result = context.injector.get(RestorePointGarageMaintenance).run(None, lambda: False)

        with then("the restore point stays usable, from its volume"):
            assert_that((result.archives_returned, result.archives_missing), equal_to((1, 0)))
            back = _row(context, row.id)
            assert_that(
                (back.status, back.storage_backend), equal_to((RestorePointStatus.READY, RestorePointStorage.PVC))
            )


def test_maintenance_fails_a_lost_archive_once_its_volume_is_being_deleted_and_keeps_that_volume(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _moved(context, tmp_path / "volume", days_ago=8)
        _update(context, row.id, pvc_released_at=datetime.now(UTC))
        _objects(context).delete(row.object_key)

        with when("maintenance finds the archive gone, and a pass follows"):
            result = context.injector.get(RestorePointGarageMaintenance).run(None, lambda: False)
            _pass(context)

        with then("the restore point fails, and a volume that may still be there is not deleted"):
            assert_that((result.archives_returned, result.archives_missing), equal_to((0, 1)))
            assert_that(_row(context, row.id).status, equal_to(RestorePointStatus.FAILED))
            _k8s(context).delete_pvc.assert_not_called()


def test_a_release_cut_short_is_finished_by_the_next_pass(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _moved(context, tmp_path / "volume", days_ago=8)
        k8s = _k8s(context)

        with when("the cluster refuses to delete the volume"):
            k8s.delete_pvc.side_effect = RuntimeError("apiserver gone")
            first = _pass(context)

        with then("the row keeps naming the volume, so it is not forgotten"):
            assert_that((first.errors, first.volumes_released), equal_to((1, 0)))
            assert_that(_row(context, row.id).pvc_name, equal_to(row.pvc_name))

        with when("the next pass can delete it"):
            k8s.delete_pvc.side_effect = None
            second = _pass(context)

        with then("it is released"):
            assert_that(second.volumes_released, equal_to(1))
            assert_that(_row(context, row.id).pvc_name, none())


def test_a_rollback_during_a_release_never_points_a_row_at_the_volume_being_deleted(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _moved(context, tmp_path / "volume", days_ago=8)
        repository = context.injector.get(RestorePointRepository)
        rolled_back = []
        _k8s(context).delete_pvc.side_effect = lambda name, namespace: rolled_back.append(
            repository.return_moved_to_volumes({row.pvc_name})
        )

        with when("an operator rolls back while a pass is deleting the old volume"):
            result = _pass(context)

        with then("that restore point stays in Garage and the release finishes"):
            assert_that((rolled_back, result.volumes_released), equal_to(([(0, 1)], 1)))
            after = _row(context, row.id)
            assert_that((after.storage_backend, after.pvc_name), equal_to((RestorePointStorage.GARAGE, None)))


def test_a_release_does_not_delete_a_volume_a_rollback_has_just_taken_back(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _moved(context, tmp_path / "volume", days_ago=8)
        context.injector.get(RestorePointRepository).return_moved_to_volumes({row.pvc_name})

        with when("a pass that read the row earlier releases its volume"):
            released = context.injector.get(RestorePointService).release_moved_volume(row)

        with then("the volume stays"):
            assert_that(released, equal_to(False))
            _k8s(context).delete_pvc.assert_not_called()


def test_a_rollback_leaves_a_restore_point_whose_volume_is_gone_or_that_is_in_use_in_garage(storage, tmp_path):
    with given(_given(storage)) as context:
        gone = _moved(context, tmp_path / "gone")
        in_use = _moved(context, tmp_path / "in-use")
        _update(context, in_use.id, status=RestorePointStatus.RESTORING)

        returned = context.injector.get(RestorePointRepository).return_moved_to_volumes({in_use.pvc_name, "other"})

        assert_that(returned, equal_to((0, 2)))
        backends = {_row(context, row.id).storage_backend for row in (gone, in_use)}
        assert_that(backends, equal_to({RestorePointStorage.GARAGE}))


@pytest.mark.parametrize(
    "busy",
    [
        {"storage_move_step": StorageMoveStep.RESTORING},
        {"managed_update_heartbeat_at": datetime.max.replace(tzinfo=UTC)},
    ],
)
def test_an_agent_in_a_storage_move_or_managed_update_keeps_the_old_volume_for_now(storage, tmp_path, busy):
    with given(_given(storage)) as context:
        _moved(context, tmp_path / "volume", days_ago=8)
        _update_agent(context, **busy)

        assert_that(_pass(context).volumes_released, equal_to(0))

        _k8s(context).delete_pvc.assert_not_called()


# --- what counts as a good copy ---------------------------------------------


@pytest.mark.parametrize("flaw", ["no_manifest", "other_key", "other_size", "copy_gone"])
def test_a_finished_job_without_a_proven_copy_leaves_the_restore_point_on_its_volume(storage, tmp_path, flaw):
    with given(_given(storage)) as context:
        archive_dir = tmp_path / "volume"
        row = _on_volume(context, archive_dir)
        _pass(context)
        job = _TransferJob(context)
        manifest = job.copy(archive_dir)
        if flaw == "other_key":
            manifest["object_key"] = "elsewhere/archive.tar.gz"
        elif flaw == "other_size":
            _update(context, row.id, archive_bytes=manifest["bytes"] + 1)
        elif flaw == "copy_gone":
            _objects(context).delete(transferred_object_key(row.id))
        job.succeed(manifest)
        if flaw == "no_manifest":
            _k8s(context).read_job_logs.return_value = ""

        result = _pass(context)

        assert_that((result.moved, result.failed), equal_to((0, 1)))
        kept = _row(context, row.id)
        assert_that((kept.storage_backend, kept.transfer_attempts), equal_to((RestorePointStorage.PVC, 1)))
        assert_that((kept.pvc_name, kept.status), equal_to((row.pvc_name, RestorePointStatus.READY)))
        reason = TRANSFER_SIZE_DETAIL if flaw == "other_size" else TRANSFER_NOT_CONFIRMED_DETAIL
        assert_that(kept.transfer_error, equal_to(reason))
        assert_that(_stored_keys(context), equal_to([]))


def test_a_failed_transfer_drops_the_upload_it_left_unfinished(storage, tmp_path):
    with given(_given(storage)) as context:
        _on_volume(context, tmp_path / "volume")
        _pass(context)
        job = _TransferJob(context)
        job.client.create_multipart_upload(Bucket=job.env[ENV_S3_BUCKET], Key=job.env[ENV_DEST_OBJECT])
        assert_that(list(_objects(context).unfinished_uploads()), has_length(1))

        job.fail()
        _pass(context)

        assert_that(list(_objects(context).unfinished_uploads()), has_length(0))


def test_a_transfer_whose_job_is_not_created_yet_is_given_time(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _on_volume(context, tmp_path / "volume")
        _pass(context)

        with then("just after the claim, no Job is no news"):
            result = _pass(context)
            assert_that((result.failed, _row(context, row.id).transfer_job_name is None), equal_to((0, False)))

        with then("minutes later it means the Job is gone"):
            _update(context, row.id, transfer_attempted_at=datetime.now(UTC) - timedelta(minutes=5))
            assert_that(_pass(context).failed, equal_to(1))


# --- who may be moved --------------------------------------------------------


@pytest.mark.parametrize("busy", ["managed_update", "capture"])
def test_a_busy_agents_restore_points_are_not_moved(storage, busy):
    with given(_given(storage)) as context:
        row = _on_volume(context)
        if busy == "managed_update":
            _update_agent(context, managed_update_heartbeat_at=datetime.now(UTC))
        else:
            _on_volume(context, status=RestorePointStatus.CAPTURING, archive_bytes=None)

        assert_that(_pass(context).started, equal_to(0))

        assert_that(_row(context, row.id).transfer_job_name, none())


@pytest.mark.parametrize(
    "fields",
    [
        {"storage_backend": RestorePointStorage.GARAGE, "object_key": "x/archive"},
        {"transfer_job_name": "rp-mv-elsewhere"},
        {"status": RestorePointStatus.RESTORING},
        {"status": RestorePointStatus.DELETING},
    ],
)
def test_only_a_settled_restore_point_on_its_volume_can_be_claimed(storage, fields):
    with given(_given(storage)) as context:
        row = _on_volume(context, **fields)

        claimed = context.injector.get(RestorePointRepository).claim_transfer(row.id, "rp-mv-new")

        assert_that(claimed, equal_to(False))
        assert_that(_row(context, row.id).transfer_job_name, equal_to(fields.get("transfer_job_name")))


@pytest.mark.parametrize(
    "fields",
    [
        {"transfer_job_name": "rp-mv-newer"},
        {"transfer_job_name": "rp-mv-mine", "storage_backend": RestorePointStorage.GARAGE, "object_key": "x/archive"},
    ],
)
def test_a_transfer_only_completes_the_claim_it_holds(storage, fields):
    with given(_given(storage)) as context:
        row = _on_volume(context, **fields)

        completed = context.injector.get(RestorePointRepository).complete_transfer(
            row.id, "rp-mv-mine", object_key="y/archive", archive_sha256="0" * 64
        )

        assert_that(completed, equal_to(False))
        assert_that(_row(context, row.id).object_key, equal_to(fields.get("object_key")))


def test_a_moving_restore_point_cannot_be_put_into_use_behind_the_apis_first_check(storage):
    with given(_given(storage)) as context:
        row = _on_volume(context, transfer_job_name="rp-mv-running")

        changed = context.injector.get(RestorePointRepository).update_status_with_event(
            row.id,
            RestorePointStatus.RESTORING,
            from_statuses=(RestorePointStatus.READY,),
            job_name="rp-res",
            event_name="agent.restore_point.restored",
            actor=MagicMock(),
            payload={},
        )

        assert_that(changed, none())
        assert_that(_row(context, row.id).status, equal_to(RestorePointStatus.READY))


def test_a_moved_restore_point_is_restored_from_garage(storage, tmp_path):
    with given(_given(storage)) as context:
        row = _moved(context, tmp_path / "volume")

        response = context.client.post(f"{_url(context)}/{row.id}/restore", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
        job = _TransferJob(context)
        assert_that(job.env[ENV_ARCHIVE_OBJECT], equal_to(row.object_key))
        claims = {
            volume.persistent_volume_claim.claim_name
            for volume in job.job.spec.template.spec.volumes
            if volume.persistent_volume_claim
        }
        assert_that(row.pvc_name in claims, equal_to(False))


# --- what is reported --------------------------------------------------------


def test_only_restore_points_with_an_archive_count_as_still_on_volumes(storage):
    with given(_given(storage)) as context:
        _on_volume(context)
        _on_volume(context, status=RestorePointStatus.FAILED)
        _on_volume(context, status=RestorePointStatus.FAILED, archive_bytes=None)

        health = context.injector.get(RestorePointService).storage_health()

        assert_that(health.on_volumes, equal_to(2))


def test_a_failed_restore_point_whose_volume_is_gone_is_reported_as_stopped(storage):
    with given(_given(storage)) as context:
        gone = _on_volume(context, status=RestorePointStatus.FAILED)
        other = _on_volume(context)
        k8s = _k8s(context)
        k8s.list_pvcs.side_effect = lambda namespace, selector="": [
            SimpleNamespace(metadata=SimpleNamespace(name=other.pvc_name))
        ]

        result = _pass(context)

        assert_that((result.started, result.given_up), equal_to((1, 1)))
        assert_that(str(gone.pvc_name) in (_row(context, gone.id).transfer_error or ""), equal_to(True))


def test_a_restore_point_refused_for_storage_says_why_and_spends_no_attempt(storage):
    with given(_given(storage)) as context:
        row = _on_volume(context)
        with patch.object(storage[1], "disk_space", return_value=GarageDiskSpace(0, 500 * _GIB)):
            result = _pass(context)

        assert_that((result.skipped_storage, result.started), equal_to((1, 0)))
        waiting = _row(context, row.id)
        assert_that((waiting.transfer_attempts, waiting.transfer_error is not None), equal_to((0, True)))
