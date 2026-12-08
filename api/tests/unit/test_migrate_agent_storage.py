from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from kubernetes import client

from api.domains.agents.models import AgentStatus
from api.domains.events.models import ActorIdentityType
from api.scripts import migrate_agent_storage as migrate
from api.scripts.migrate_agent_storage import Step

GIB = 1024**3
MIB = 1024**2
TARGET = "rook-ceph-block-main"


@pytest.mark.parametrize(
    ("used", "size"),
    [
        (0, "1Gi"),
        (600 * MIB, "1Gi"),
        (GIB, "2Gi"),
        (int(3.2 * GIB), "5Gi"),
    ],
)
def test_a_volume_gets_half_again_what_it_holds_and_never_less_than_1gi(used, size):
    assert migrate.volume_size_for(used) == size


@pytest.mark.parametrize(
    ("current", "temporary", "step"),
    [
        ("local-path", False, Step.COPY_OUT),
        ("local-path", True, Step.COPY_OUT),
        (None, True, Step.CREATE_AND_COPY_BACK),
        (TARGET, True, Step.COPY_BACK),
        (TARGET, False, Step.DONE),
        (None, False, Step.NO_VOLUME),
    ],
)
def test_the_next_step_follows_from_what_the_cluster_holds(current, temporary, step):
    assert migrate.next_step(current, temporary, TARGET) is step


class FakeCluster:
    """Volumes by name: (storage class, requested size, contents)."""

    def __init__(self, volumes, *, used=500 * MIB, fail_copy_to=None):
        self.volumes = dict(volumes)
        self.used = used
        self.fail_copy_to = fail_copy_to
        self.calls = []

    def storage_class(self, name):
        volume = self.volumes.get(name)
        return volume[0] if volume else None

    def requested_size(self, name):
        return self.volumes[name][1]

    def measure(self, name):
        self.calls.append(("measure", name))
        return self.used

    def create_volume(self, name, storage_class, size):
        self.calls.append(("create", name, storage_class, size))
        self.volumes[name] = (storage_class, size, None)

    def copy(self, source, dest):
        self.calls.append(("copy", source, dest))
        if dest == self.fail_copy_to:
            raise migrate.CopyFailed(f"copy into {dest} did not match")
        cls, size, _ = self.volumes[dest]
        self.volumes[dest] = (cls, size, self.volumes[source][2])

    def delete_volume(self, name):
        self.calls.append(("delete", name))
        del self.volumes[name]


def test_a_volume_moves_to_the_target_class_with_its_contents():
    cluster = FakeCluster({"agent-1": ("local-path", "1Gi", "data")}, used=1200 * MIB)

    migrate.move_volume(cluster, "agent-1", TARGET)

    assert cluster.volumes == {"agent-1": (TARGET, "2Gi", "data")}
    assert cluster.calls == [
        ("measure", "agent-1"),
        ("create", "agent-1-move", TARGET, "2Gi"),
        ("copy", "agent-1", "agent-1-move"),
        ("delete", "agent-1"),
        ("create", "agent-1", TARGET, "2Gi"),
        ("copy", "agent-1-move", "agent-1"),
        ("delete", "agent-1-move"),
    ]


def test_the_old_volume_is_kept_when_the_first_copy_does_not_match():
    cluster = FakeCluster({"agent-1": ("local-path", "1Gi", "data")}, fail_copy_to="agent-1-move")

    with pytest.raises(migrate.CopyFailed):
        migrate.move_volume(cluster, "agent-1", TARGET)

    assert cluster.volumes["agent-1"] == ("local-path", "1Gi", "data")
    assert ("delete", "agent-1") not in cluster.calls


def test_the_temporary_copy_is_kept_when_the_copy_back_does_not_match():
    cluster = FakeCluster({"agent-1": ("local-path", "1Gi", "data")}, fail_copy_to="agent-1")

    with pytest.raises(migrate.CopyFailed):
        migrate.move_volume(cluster, "agent-1", TARGET)

    assert cluster.volumes["agent-1-move"][2] == "data"
    assert ("delete", "agent-1-move") not in cluster.calls


def test_a_rerun_after_the_old_volume_was_deleted_finishes_from_the_temporary_copy():
    cluster = FakeCluster({"agent-1-move": (TARGET, "3Gi", "data")})

    migrate.move_volume(cluster, "agent-1", TARGET)

    assert cluster.volumes == {"agent-1": (TARGET, "3Gi", "data")}
    assert ("measure", "agent-1") not in cluster.calls


def test_a_rerun_after_a_partial_first_copy_starts_that_copy_again():
    cluster = FakeCluster({"agent-1": ("local-path", "1Gi", "data"), "agent-1-move": (TARGET, "1Gi", None)})

    migrate.move_volume(cluster, "agent-1", TARGET)

    assert cluster.volumes == {"agent-1": (TARGET, "1Gi", "data")}
    assert cluster.calls[0] == ("delete", "agent-1-move")


def test_a_volume_already_on_the_target_class_is_left_alone():
    cluster = FakeCluster({"agent-1": (TARGET, "1Gi", "data")})

    migrate.move_volume(cluster, "agent-1", TARGET)

    assert cluster.calls == []


def test_an_agent_without_a_volume_is_left_alone():
    cluster = FakeCluster({})

    migrate.move_volume(cluster, "agent-1", TARGET)

    assert cluster.volumes == {}
    assert cluster.calls == []


AGENT_ID = UUID("11111111-1111-1111-1111-111111111111")
ORG_ID = UUID("22222222-2222-2222-2222-222222222222")


def test_the_copy_job_mounts_the_source_read_only_and_runs_the_copy_program_as_root():
    job = migrate.build_copy_job(
        "storage-move-abc", "ns", "registry/api:1", "pull", source="agent-1", dest="agent-1-move"
    )

    pod = job.spec.template.spec
    container = pod.containers[0]
    mounts = {mount.mount_path: mount for mount in container.volume_mounts}
    claims = {volume.name: volume.persistent_volume_claim for volume in pod.volumes}
    assert claims["source"].claim_name == "agent-1" and claims["source"].read_only is True
    assert claims["dest"].claim_name == "agent-1-move" and not claims["dest"].read_only
    assert mounts["/source"].read_only is True
    assert container.command == ["python", "-m", "api.scripts.agent_volume_copy"]
    assert {env.name: env.value for env in container.env} == {"SOURCE_DIR": "/source", "DEST_DIR": "/dest"}
    assert container.security_context.run_as_user == 0
    assert container.image == "registry/api:1"
    assert pod.image_pull_secrets[0].name == "pull"
    assert pod.restart_policy == "Never"
    assert job.spec.backoff_limit == 0
    assert job.metadata.labels["agentbarn.io/component"] == "storage-move"


def test_the_measure_job_mounts_only_the_source():
    job = migrate.build_copy_job("storage-move-abc", "ns", "registry/api:1", None, source="agent-1", dest=None)

    container = job.spec.template.spec.containers[0]
    assert [volume.name for volume in job.spec.template.spec.volumes] == ["source"]
    assert {env.name: env.value for env in container.env} == {"SOURCE_DIR": "/source", "MODE": "measure"}
    assert job.spec.template.spec.image_pull_secrets is None


def test_a_recreated_agent_volume_carries_the_labels_the_api_gives_it():
    volume = migrate.build_volume(f"agent-{AGENT_ID}", "ns", TARGET, "3Gi", agent_id=AGENT_ID, org_id=ORG_ID)

    assert volume.metadata.labels == {
        "app": f"agent-{AGENT_ID}",
        "org-id": str(ORG_ID),
        "agentbarn.io/component": "agent",
    }
    assert volume.spec.storage_class_name == TARGET
    assert volume.spec.resources.requests == {"storage": "3Gi"}
    assert volume.spec.access_modes == ["ReadWriteOnce"]


def test_the_temporary_volume_is_labelled_apart_from_agent_volumes():
    volume = migrate.build_volume(f"agent-{AGENT_ID}-move", "ns", TARGET, "3Gi", agent_id=AGENT_ID, org_id=ORG_ID)

    assert volume.metadata.labels == {
        "agentbarn.io/component": "storage-move",
        "agentbarn.io/agent-id": str(AGENT_ID),
        "org-id": str(ORG_ID),
    }


def _job(name, claims, *, active=0, succeeded=0, failed=0):
    return client.V1Job(
        metadata=client.V1ObjectMeta(name=name),
        spec=client.V1JobSpec(
            template=client.V1PodTemplateSpec(
                spec=client.V1PodSpec(
                    containers=[],
                    volumes=[
                        client.V1Volume(
                            name=claim,
                            persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name=claim),
                        )
                        for claim in claims
                    ],
                )
            )
        ),
        status=client.V1JobStatus(active=active, succeeded=succeeded, failed=failed),
    )


class FakeKubernetes:
    def __init__(self, claims, jobs):
        self.claims = set(claims)
        self.jobs = {job.metadata.name: job for job in jobs}
        self.calls = []

    def list_jobs(self, namespace, label_selector=""):
        return list(self.jobs.values())

    def delete_job(self, name, namespace):
        self.calls.append(("delete job", name))
        self.jobs.pop(name)

    def get_pod_name_for_job(self, name, namespace):
        return None

    def delete_pvc(self, name, namespace):
        self.calls.append(("delete volume", name))
        self.claims.discard(name)

    def get_pvc(self, name, namespace):
        return SimpleNamespace(metadata=SimpleNamespace(deletion_timestamp=None)) if name in self.claims else None


def test_finished_jobs_that_mount_a_volume_are_deleted_before_it_so_their_pods_do_not_hold_it():
    volume = f"agent-{AGENT_ID}"
    k8s = FakeKubernetes(
        [volume, "other"],
        [
            _job("captured", [volume, "restore-point-1"], succeeded=1),
            _job("gave-up", [volume], failed=1),
            _job("still-reading", [volume], active=1),
            _job("elsewhere", ["other"], succeeded=1),
        ],
    )
    volumes = migrate.KubernetesVolumes(k8s, "ns", "registry/api:1", None, _agent())

    volumes.delete_volume(volume)

    assert k8s.calls == [("delete job", "captured"), ("delete job", "gave-up"), ("delete volume", volume)]
    assert set(k8s.jobs) == {"still-reading", "elsewhere"}


class FakeAgentService:
    def __init__(self, agent, *, lock_free=True, restore_busy=False, pods_after_stop=False, claims=()):
        self.agent = agent
        self.lock_free = lock_free
        self.restore_busy = restore_busy
        self.pods_after_stop = pods_after_stop
        self.claims = list(claims)
        self.calls = []
        self.repository = self
        self.restore_points = self
        self.k8s = self
        self.config = SimpleNamespace(k8s_namespace="ns")

    def list_pvcs(self, namespace):
        return self.claims

    @contextmanager
    def lifecycle_lock(self, agent_id):
        self.calls.append(("lock", agent_id))
        yield self.lock_free

    def get_by_id(self, agent_id):
        return self.agent

    def has_blocking_operation(self, agent_id):
        return self.restore_busy

    def _cancel_scheduled_captures(self, agent):
        self.calls.append(("cancel scheduled captures", agent.id))

    def has_pods_for_deployment(self, name, namespace):
        return self.pods_after_stop or self.agent.status == AgentStatus.RUNNING

    def _stop_agent_unchecked(self, agent, actor):
        self.calls.append(("stop", actor.type))
        agent.status = AgentStatus.STOPPED
        return agent

    def _start_agent_unchecked(self, agent, actor):
        self.calls.append(("start", actor.type))
        agent.status = AgentStatus.RUNNING
        return agent


def _agent(status=AgentStatus.RUNNING, **fields):
    values = {
        "id": AGENT_ID,
        "organization_id": ORG_ID,
        "status": status,
        "deleted_at": None,
        "parent_agent_id": None,
        "managed_update_heartbeat_at": None,
    }
    return SimpleNamespace(**(values | fields))


def _migrate(service, cluster, *, dry_run=False):
    return migrate.migrate_agent(service, AGENT_ID, "ns", TARGET, lambda agent: cluster, dry_run=dry_run)


def test_a_running_agent_is_stopped_moved_and_started_again():
    service = FakeAgentService(_agent())
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")})

    assert _migrate(service, cluster) == "moved"

    assert cluster.volumes == {f"agent-{AGENT_ID}": (TARGET, "1Gi", "data")}
    assert service.calls == [
        ("lock", AGENT_ID),
        ("cancel scheduled captures", AGENT_ID),
        ("stop", ActorIdentityType.SYSTEM),
        ("start", ActorIdentityType.SYSTEM),
    ]


def test_a_stopped_agent_is_moved_and_left_stopped():
    service = FakeAgentService(_agent(AgentStatus.STOPPED))
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")})

    assert _migrate(service, cluster) == "moved"

    assert service.calls == [("lock", AGENT_ID), ("cancel scheduled captures", AGENT_ID)]
    assert cluster.storage_class(f"agent-{AGENT_ID}") == TARGET


def test_a_failed_move_leaves_the_agent_stopped():
    service = FakeAgentService(_agent())
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")}, fail_copy_to=f"agent-{AGENT_ID}")

    result = _migrate(service, cluster)

    assert result.startswith("failed")
    assert service.agent.status == AgentStatus.STOPPED
    assert ("start", ActorIdentityType.SYSTEM) not in service.calls


@pytest.mark.parametrize(
    ("service", "reason"),
    [
        (FakeAgentService(_agent(), lock_free=False), "a lifecycle operation is in progress"),
        (FakeAgentService(_agent(), restore_busy=True), "a restore point operation is in progress"),
        (FakeAgentService(_agent(parent_agent_id=uuid4())), "it shares its parent's volume"),
        (FakeAgentService(_agent(deleted_at=datetime.now(UTC))), "it is deleted"),
        (
            FakeAgentService(_agent(managed_update_heartbeat_at=datetime.now(UTC) + timedelta(days=1))),
            "a managed update is in progress",
        ),
        (FakeAgentService(_agent(AgentStatus.ERROR)), "its pod still exists"),
    ],
)
def test_a_busy_or_unsuitable_agent_is_skipped_untouched(service, reason):
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")})
    service.pods_after_stop = service.pods_after_stop or service.agent.status == AgentStatus.ERROR

    assert _migrate(service, cluster) == f"skipped: {reason}"

    assert cluster.calls == []
    assert [call for call in service.calls if call[0] != "lock"] == []


def test_an_agent_whose_pod_outlives_the_stop_is_left_stopped_and_untouched():
    service = FakeAgentService(_agent(), pods_after_stop=True)
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")})

    assert _migrate(service, cluster) == "failed: its pod is still running after the stop"

    assert cluster.calls == []


def test_a_dry_run_reports_the_next_step_and_changes_nothing():
    service = FakeAgentService(_agent())
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")})

    assert _migrate(service, cluster, dry_run=True) == f"would move: {Step.COPY_OUT.value}"

    assert cluster.calls == []
    assert service.calls == [("lock", AGENT_ID)]


def test_an_agent_already_on_the_target_class_is_not_stopped():
    service = FakeAgentService(_agent())
    cluster = FakeCluster({f"agent-{AGENT_ID}": (TARGET, "1Gi", "data")})

    assert _migrate(service, cluster) == Step.DONE.value

    assert service.calls == [("lock", AGENT_ID)]


def _claim(name, storage_class):
    return SimpleNamespace(metadata=SimpleNamespace(name=name), spec=SimpleNamespace(storage_class_name=storage_class))


def test_all_picks_agents_whose_volume_or_temporary_copy_is_not_settled_on_the_target():
    moved, pending, halfway = uuid4(), uuid4(), uuid4()
    claims = [
        _claim(f"agent-{moved}", TARGET),
        _claim(f"agent-{pending}", "local-path"),
        _claim(f"agent-{halfway}-move", TARGET),
        _claim("restore-point-0b5f3f0e-1d7e-4c51-9a63-3b1a3f8f2b11", "local-path"),
        _claim("data-postgres-app-0", "local-path"),
    ]

    assert migrate.agents_to_move(claims, TARGET) == [pending, halfway]


def _run(service, cluster, *, namespace="ns", agent_ids=(AGENT_ID,), apply=False):
    return migrate.run(
        service,
        namespace=namespace,
        target_class=TARGET,
        agent_ids=list(agent_ids),
        apply=apply,
        volumes_for=lambda agent: cluster,
    )


def test_without_apply_the_command_is_a_dry_run():
    assert migrate.parse_args(["--namespace", "ns", "--target-class", TARGET, "--all"]).apply is False


def test_the_command_needs_agents_or_all_but_not_both():
    with pytest.raises(SystemExit):
        migrate.parse_args(["--namespace", "ns", "--target-class", TARGET])
    with pytest.raises(SystemExit):
        migrate.parse_args(["--namespace", "ns", "--target-class", TARGET, "--all", "--agent", str(AGENT_ID)])


def test_a_dry_run_changes_nothing_and_succeeds(capsys):
    service = FakeAgentService(_agent())
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")})

    assert _run(service, cluster) == 0

    assert cluster.calls == []
    assert f"{AGENT_ID}: would move" in capsys.readouterr().out


def test_another_namespace_than_the_apis_own_is_refused_before_anything_is_touched():
    service = FakeAgentService(_agent())
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")})

    with pytest.raises(ValueError, match="agent-farm"):
        _run(service, cluster, namespace="agent-farm", apply=True)

    assert service.calls == []
    assert cluster.calls == []


def test_all_moves_every_agent_the_cluster_shows_unsettled():
    service = FakeAgentService(_agent(), claims=[_claim(f"agent-{AGENT_ID}", "local-path")])
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")})

    assert _run(service, cluster, agent_ids=(), apply=True) == 0

    assert cluster.storage_class(f"agent-{AGENT_ID}") == TARGET


def test_a_failed_move_fails_the_command():
    service = FakeAgentService(_agent())
    cluster = FakeCluster({f"agent-{AGENT_ID}": ("local-path", "1Gi", "data")}, fail_copy_to=f"agent-{AGENT_ID}")

    assert _run(service, cluster, apply=True) == 1
