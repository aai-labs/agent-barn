"""Move Agent volumes to another StorageClass, keeping what they hold, for an operator
maintenance task such as leaving local-path for block storage that enforces sizes.

Run this inside the target ``agentbarn-api`` pod. The command is dry-run by default.
Each running Agent is stopped for its move and started again; stopped Agents stay stopped.

Example::

    python -m api.scripts.migrate_agent_storage --namespace agent-farm-staging \\
        --target-class rook-ceph-block-main --all --apply

A volume's StorageClass can't change in place, and an Agent's volume is always named
`agent-<id>`. So each volume is copied out to a temporary volume on the target class, the
old one is deleted, `agent-<id>` is created again on the target class, and the copy comes
back. Every copy is compared with its source before the source is deleted.

The next step is worked out from what the cluster holds each time, never from a record of
an earlier run, so a run that stops anywhere is finished by running it again.
"""

import argparse
import enum
import json
import logging
import math
import re
import secrets
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol
from uuid import UUID

from kubernetes import client

from api.core.utils import create_injector
from api.domains.agents.models import Agent, AgentStatus, managed_update_in_flight
from api.domains.agents.service import AgentService
from api.domains.events.models import ActorIdentity, ActorIdentityType

logger = logging.getLogger(__name__)

GIB = 1024**3
# Half again what a volume holds, so a moved Agent isn't full the moment it starts.
HEADROOM = 1.5
MINIMUM_GIB = 1
TEMPORARY_SUFFIX = "-move"
# A move takes at most three steps; more means the cluster isn't doing what was asked.
_MAX_STEPS = 6

COMPONENT_LABEL_KEY = "agentbarn.io/component"
COMPONENT = "storage-move"
# Run in the copy Job from the API image, which ships this package.
COPY_COMMAND = ["python", "-m", "api.scripts.agent_volume_copy"]
SOURCE_MOUNT_PATH = "/source"
DEST_MOUNT_PATH = "/dest"
JOB_TIMEOUT_SECONDS = 3600
POLL_SECONDS = 2.0
_JOB_RESOURCES = client.V1ResourceRequirements(
    requests={"memory": "128Mi", "cpu": "50m"},
    limits={"memory": "512Mi", "cpu": "500m"},
)
_AGENT_VOLUME = re.compile(rf"agent-([0-9a-f-]{{36}})({re.escape(TEMPORARY_SUFFIX)})?")
ACTOR = ActorIdentity(type=ActorIdentityType.SYSTEM, id="storage-migration")


class CopyFailed(Exception):
    pass


class Step(enum.Enum):
    COPY_OUT = "copy the volume to a temporary one on the target class, then delete it"
    CREATE_AND_COPY_BACK = "create the volume on the target class and copy the temporary one back"
    COPY_BACK = "copy the temporary volume back, then delete it"
    DONE = "the volume is on the target class"
    NO_VOLUME = "there is no volume to move"


class Volumes(Protocol):
    def storage_class(self, name: str) -> str | None:
        """The volume's StorageClass, or None when there is no such volume."""

    def requested_size(self, name: str) -> str: ...

    def measure(self, name: str) -> int:
        """Bytes the volume's files hold."""

    def create_volume(self, name: str, storage_class: str, size: str) -> None: ...

    def copy(self, source: str, dest: str) -> None:
        """Copy source into dest and check the copy; raise CopyFailed if it differs."""

    def delete_volume(self, name: str) -> None:
        """Delete the volume and wait until it is gone."""


def temporary_name(volume: str) -> str:
    return f"{volume}{TEMPORARY_SUFFIX}"


def volume_size_for(used_bytes: int) -> str:
    return f"{max(MINIMUM_GIB, math.ceil(used_bytes * HEADROOM / GIB))}Gi"


def next_step(current_class: str | None, temporary_exists: bool, target_class: str) -> Step:
    if current_class is None:
        return Step.CREATE_AND_COPY_BACK if temporary_exists else Step.NO_VOLUME
    if current_class != target_class:
        # The volume is still on the old class, so any temporary copy is from an attempt
        # that stopped before it was checked: start that copy again.
        return Step.COPY_OUT
    return Step.COPY_BACK if temporary_exists else Step.DONE


def move_volume(volumes: Volumes, volume: str, target_class: str) -> None:
    temporary = temporary_name(volume)
    for _ in range(_MAX_STEPS):
        step = next_step(volumes.storage_class(volume), volumes.storage_class(temporary) is not None, target_class)
        if step in (Step.DONE, Step.NO_VOLUME):
            return
        if step is Step.COPY_OUT:
            if volumes.storage_class(temporary) is not None:
                volumes.delete_volume(temporary)
            volumes.create_volume(temporary, target_class, volume_size_for(volumes.measure(volume)))
            volumes.copy(volume, temporary)
            volumes.delete_volume(volume)
        elif step is Step.CREATE_AND_COPY_BACK:
            volumes.create_volume(volume, target_class, volumes.requested_size(temporary))
            volumes.copy(temporary, volume)
            volumes.delete_volume(temporary)
        else:
            volumes.copy(temporary, volume)
            volumes.delete_volume(temporary)
    raise RuntimeError(f"{volume} did not reach {target_class} in {_MAX_STEPS} steps")


def build_volume(
    name: str, namespace: str, storage_class: str, size: str, *, agent_id: UUID, org_id: UUID
) -> client.V1PersistentVolumeClaim:
    """An Agent volume with the labels the API gives it, or the temporary copy of one."""
    if name.endswith(TEMPORARY_SUFFIX):
        labels = {COMPONENT_LABEL_KEY: COMPONENT, "agentbarn.io/agent-id": str(agent_id), "org-id": str(org_id)}
    else:
        labels = {"app": f"agent-{agent_id}", "org-id": str(org_id), COMPONENT_LABEL_KEY: "agent"}
    return client.V1PersistentVolumeClaim(
        metadata=client.V1ObjectMeta(name=name, namespace=namespace, labels=labels),
        spec=client.V1PersistentVolumeClaimSpec(
            access_modes=["ReadWriteOnce"],
            storage_class_name=storage_class,
            resources=client.V1ResourceRequirements(requests={"storage": size}),
        ),
    )


def _claim(name: str, claim_name: str, read_only: bool) -> client.V1Volume:
    return client.V1Volume(
        name=name,
        persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name=claim_name, read_only=read_only),
    )


def build_copy_job(
    name: str, namespace: str, image: str, image_pull_secret: str | None, *, source: str, dest: str | None
) -> client.V1Job:
    """A Job copying `source` into `dest`, or with no `dest`, measuring what `source` holds."""
    volumes = [_claim("source", source, read_only=True)]
    mounts = [client.V1VolumeMount(name="source", mount_path=SOURCE_MOUNT_PATH, read_only=True)]
    env = [client.V1EnvVar(name="SOURCE_DIR", value=SOURCE_MOUNT_PATH)]
    if dest is None:
        env.append(client.V1EnvVar(name="MODE", value="measure"))
    else:
        volumes.append(_claim("dest", dest, read_only=False))
        mounts.append(client.V1VolumeMount(name="dest", mount_path=DEST_MOUNT_PATH))
        env.append(client.V1EnvVar(name="DEST_DIR", value=DEST_MOUNT_PATH))
    labels = {COMPONENT_LABEL_KEY: COMPONENT}
    return client.V1Job(
        metadata=client.V1ObjectMeta(name=name, namespace=namespace, labels=labels),
        spec=client.V1JobSpec(
            backoff_limit=0,
            active_deadline_seconds=JOB_TIMEOUT_SECONDS,
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels=labels),
                spec=client.V1PodSpec(
                    restart_policy="Never",
                    image_pull_secrets=(
                        [client.V1LocalObjectReference(name=image_pull_secret)] if image_pull_secret else None
                    ),
                    containers=[
                        client.V1Container(
                            name="copy",
                            image=image,
                            command=COPY_COMMAND,
                            env=env,
                            # Root, to read files of any owner and give the copy the same owners.
                            security_context=client.V1SecurityContext(run_as_user=0),
                            resources=_JOB_RESOURCES,
                            volume_mounts=mounts,
                        )
                    ],
                    volumes=volumes,
                ),
            ),
        ),
    )


def _mounted_claims(job: client.V1Job) -> set[str]:
    template = job.spec.template if job.spec is not None else None
    volumes = template.spec.volumes if template is not None and template.spec is not None else None
    return {v.persistent_volume_claim.claim_name for v in volumes or [] if v.persistent_volume_claim is not None}


class KubernetesVolumes:
    """`Volumes` for one Agent, through the API's Kubernetes client."""

    def __init__(self, k8s: Any, namespace: str, image: str, image_pull_secret: str | None, agent: Agent) -> None:
        self.k8s = k8s
        self.namespace = namespace
        self.image = image
        self.image_pull_secret = image_pull_secret
        self.agent = agent

    def storage_class(self, name: str) -> str | None:
        claim = self.k8s.get_pvc(name, self.namespace)
        if claim is not None and claim.metadata.deletion_timestamp is not None:
            # A delete an earlier run started and didn't see finish.
            self._wait_until_gone(name)
            return None
        return None if claim is None else claim.spec.storage_class_name

    def requested_size(self, name: str) -> str:
        return self.k8s.get_pvc(name, self.namespace).spec.resources.requests["storage"]

    def measure(self, name: str) -> int:
        return self._run(source=name, dest=None)["bytes"]

    def create_volume(self, name: str, storage_class: str, size: str) -> None:
        logger.info("Creating %s on %s at %s", name, storage_class, size)
        self.k8s.create_pvc(
            self.namespace,
            build_volume(
                name, self.namespace, storage_class, size, agent_id=self.agent.id, org_id=self.agent.organization_id
            ),
        )

    def copy(self, source: str, dest: str) -> None:
        summary = self._run(source=source, dest=dest)
        logger.info("Copied %s into %s: %s files, %s bytes", source, dest, summary["files"], summary["bytes"])

    def delete_volume(self, name: str) -> None:
        self._delete_finished_jobs_mounting(name)
        logger.info("Deleting %s", name)
        self.k8s.delete_pvc(name, self.namespace)
        self._wait_until_gone(name)

    def _delete_finished_jobs_mounting(self, name: str) -> None:
        """A finished Job's pods count as using the volume until the Job's TTL reaps them, which
        holds its deletion that long. A Job still running is left alone, and the delete waits."""
        for job in self.k8s.list_jobs(self.namespace):
            status = job.status
            finished = status is not None and not status.active and bool(status.succeeded or status.failed)
            if finished and name in _mounted_claims(job):
                logger.info("Deleting finished Job %s, which mounts %s", job.metadata.name, name)
                self.k8s.delete_job(job.metadata.name, self.namespace)

    def _wait_until_gone(self, name: str) -> None:
        deadline = time.monotonic() + JOB_TIMEOUT_SECONDS
        while self.k8s.get_pvc(name, self.namespace) is not None:
            if time.monotonic() > deadline:
                raise RuntimeError(f"{name} was not deleted; check what still mounts it")
            time.sleep(POLL_SECONDS)

    def _run(self, *, source: str, dest: str | None) -> dict[str, Any]:
        name = f"{COMPONENT}-{secrets.token_hex(4)}"
        job = build_copy_job(name, self.namespace, self.image, self.image_pull_secret, source=source, dest=dest)
        self.k8s.create_job(self.namespace, job)
        try:
            exit_code = self._wait_for_job(name)
            output = self.k8s.read_job_logs(name, self.namespace, tail_lines=5, container="copy") or ""
        finally:
            # The Job's pod holds both volumes until it is gone.
            self.k8s.delete_job(name, self.namespace)
            self._wait_for_pods_gone(name)
        last_line = output.strip().splitlines()[-1] if output.strip() else "{}"
        result = json.loads(last_line)
        if exit_code != 0 or "error" in result:
            raise CopyFailed(f"{name} ({source} -> {dest}) failed: {result.get('error') or output.strip()}")
        return result

    def _wait_for_job(self, name: str) -> int:
        deadline = time.monotonic() + JOB_TIMEOUT_SECONDS + 60
        while time.monotonic() < deadline:
            job = self.k8s.get_job(name, self.namespace)
            status = job.status if job is not None else None
            if status is not None and (status.succeeded or status.failed):
                return 0 if status.succeeded else (self.k8s.get_job_exit_code(name, self.namespace) or 1)
            time.sleep(POLL_SECONDS)
        raise CopyFailed(f"{name} did not finish in {JOB_TIMEOUT_SECONDS}s")

    def _wait_for_pods_gone(self, job_name: str) -> None:
        deadline = time.monotonic() + 300
        while self.k8s.get_pod_name_for_job(job_name, self.namespace) is not None and time.monotonic() < deadline:
            time.sleep(POLL_SECONDS)


def migrate_agent(
    service: AgentService,
    agent_id: UUID,
    namespace: str,
    target_class: str,
    volumes_for: Callable[[Agent], Volumes],
    *,
    dry_run: bool = False,
) -> str:
    """Move one Agent's volume under its lifecycle lock, so nothing starts it mid-move."""
    with service.repository.lifecycle_lock(agent_id) as acquired:
        if not acquired:
            return "skipped: a lifecycle operation is in progress"
        agent = service.repository.get_by_id(agent_id)
        if agent is None or agent.deleted_at is not None:
            return "skipped: it is deleted"
        if agent.parent_agent_id is not None:
            return "skipped: it shares its parent's volume"
        if managed_update_in_flight(agent):
            return "skipped: a managed update is in progress"
        if service.restore_points.has_blocking_operation(agent.id):
            return "skipped: a restore point operation is in progress"
        name = f"agent-{agent.id}"
        was_running = agent.status == AgentStatus.RUNNING
        if not was_running and service.k8s.has_pods_for_deployment(name, namespace):
            return "skipped: its pod still exists"
        volumes = volumes_for(agent)
        step = next_step(
            volumes.storage_class(name), volumes.storage_class(temporary_name(name)) is not None, target_class
        )
        if step in (Step.DONE, Step.NO_VOLUME):
            return step.value
        if dry_run:
            return f"would move: {step.value}"
        # A scheduled snapshot reads the volume beside the running Agent and blocks nothing,
        # so it can still be running here. The move needs the volume to itself, as a restore does.
        service.restore_points._cancel_scheduled_captures(agent)
        if was_running:
            agent = service._stop_agent_unchecked(agent, ACTOR)
            if service.k8s.has_pods_for_deployment(name, namespace):
                return "failed: its pod is still running after the stop"
        try:
            move_volume(volumes, name, target_class)
        except Exception as exc:
            logger.exception("Moving %s failed; the Agent is left stopped", name)
            return f"failed: {exc}"
        if was_running:
            service._start_agent_unchecked(agent, ACTOR)
        return "moved"


def agents_to_move(claims: list[Any], target_class: str) -> list[UUID]:
    """Agents with a volume, or a temporary copy, not yet settled on the target class.

    Read from the cluster by name rather than label: the oldest Agent volumes predate the
    labels, and a run that stopped after deleting a volume has only its temporary copy left.
    """
    agents = []
    for claim in claims:
        match = _AGENT_VOLUME.fullmatch(claim.metadata.name)
        if match is None:
            continue
        temporary = match.group(2) is not None
        if temporary or claim.spec.storage_class_name != target_class:
            agent_id = UUID(match.group(1))
            if agent_id not in agents:
                agents.append(agent_id)
    return agents


def run(
    service: AgentService,
    *,
    namespace: str,
    target_class: str,
    agent_ids: list[UUID],
    apply: bool,
    volumes_for: Callable[[Agent], Volumes],
) -> int:
    if namespace != service.config.k8s_namespace:
        raise ValueError(
            f"Requested namespace {namespace!r} does not match this API deployment's "
            f"K8S_NAMESPACE {service.config.k8s_namespace!r}"
        )
    agent_ids = agent_ids or agents_to_move(service.k8s.list_pvcs(namespace), target_class)
    results: dict[str, int] = {}
    for agent_id in agent_ids:
        result = migrate_agent(service, agent_id, namespace, target_class, volumes_for, dry_run=not apply)
        print(f"{agent_id}: {result}", flush=True)
        key = result.split(":")[0]
        results[key] = results.get(key, 0) + 1
    print(json.dumps(results))
    return 1 if results.get("failed") else 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--target-class", required=True, help="The StorageClass to move Agent volumes to.")
    parser.add_argument("--agent", action="append", type=UUID, default=[], help="An Agent to move; repeatable.")
    parser.add_argument("--all", action="store_true", help="Every Agent with a volume not yet on the target.")
    parser.add_argument("--apply", action="store_true", help="Move the volumes; omit for a dry run.")
    args = parser.parse_args(argv)
    if bool(args.agent) == args.all:
        parser.error("give --agent (one or more) or --all")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # httpx logs every request URL at INFO, and LiteLLM key lookups carry the key in the URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    service = create_injector().get(AgentService)
    config = service.config

    def volumes_for(agent: Agent) -> Volumes:
        return KubernetesVolumes(
            service.k8s, args.namespace, config.api_image, config.agent_image_pull_secret or None, agent
        )

    return run(
        service,
        namespace=args.namespace,
        target_class=args.target_class,
        agent_ids=args.agent,
        apply=args.apply,
        volumes_for=volumes_for,
    )


if __name__ == "__main__":
    raise SystemExit(main())
