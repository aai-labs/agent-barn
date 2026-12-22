import secrets
from dataclasses import dataclass, field
from uuid import UUID

from kubernetes import client

from api.domains.agents.restore_point_job import (
    ENV_ARCHIVE,
    ENV_ARCHIVE_CONTENT_BYTES,
    ENV_ARCHIVE_FORMAT,
    ENV_ARCHIVE_LIMITED_BY,
    ENV_ARCHIVE_OBJECT,
    ENV_ARCHIVE_SHA256,
    ENV_BACKUP,
    ENV_BACKUP_OBJECT,
    ENV_DEST,
    ENV_DEST_OBJECT,
    ENV_FIT_CHECK,
    ENV_MAX_ARCHIVE_BYTES,
    ENV_MODE,
    ENV_OWNER,
    ENV_RUNTIME,
    ENV_S3_ACCESS_KEY_ID,
    ENV_S3_BUCKET,
    ENV_S3_ENDPOINT,
    ENV_S3_SECRET_ACCESS_KEY,
    ENV_SOURCE,
    ENV_TARGET,
    FIT_CHECK_SKIPPED,
    LIMITED_BY_GARAGE,
    MODE_CAPTURE,
    MODE_RESTORE,
    MODE_TRANSFER,
    OWNER_RECORDED,
)

COMPONENT_LABEL = "restore-point"
COMPONENT_LABEL_KEY = "agentbarn.io/component"
AGENT_ID_LABEL_KEY = "agentbarn.io/agent-id"
RESTORE_POINT_ID_LABEL_KEY = "agentbarn.io/restore-point-id"

PVC_NAME_PREFIX = "restore-point-"
CAPTURE_JOB_NAME_PREFIX = "rp-cap-"
RESTORE_JOB_NAME_PREFIX = "rp-res-"
TRANSFER_JOB_NAME_PREFIX = "rp-mv-"
_UUID_LENGTH = 36

SOURCE_MOUNT_PATH = "/source"
DEST_MOUNT_PATH = "/dest"
TARGET_MOUNT_PATH = "/target"
BACKUP_MOUNT_PATH = "/backup"
ARCHIVE_MOUNT_PATH = "/archive"

_ENTRYPOINT = ["python", "-c", "from api.domains.agents.restore_point_job import main; main()"]

_TTL_SECONDS_AFTER_FINISHED = 3600
_CAPTURE_BACKOFF_LIMIT = 1
_RESTORE_BACKOFF_LIMIT = 0

_JOB_RESOURCES = client.V1ResourceRequirements(
    requests={"memory": "128Mi", "cpu": "50m"},
    limits={"memory": "512Mi", "cpu": "500m"},
)
# A Job that reaches Garage compresses with zstd and holds two 64 MiB parts in flight.
_GARAGE_JOB_RESOURCES = client.V1ResourceRequirements(
    requests={"memory": "256Mi", "cpu": "100m"},
    limits={"memory": "768Mi", "cpu": "2"},
)


@dataclass(frozen=True)
class GarageAccess:
    """How a Job reaches its Agent's restore point bucket. The key is in the Job's own Secret."""

    endpoint: str
    bucket: str
    secret_name: str


@dataclass(frozen=True)
class JobCredentials:
    access_key: str
    secret_key: str = field(repr=False)


def job_secret_name(job_name: str) -> str:
    return job_name


def restore_point_resource_name(restore_point_id: UUID) -> str:
    return f"{PVC_NAME_PREFIX}{restore_point_id}"


def capture_job_name(restore_point_id: UUID) -> str:
    return f"{CAPTURE_JOB_NAME_PREFIX}{restore_point_id}"


def restore_job_name(restore_point_id: UUID) -> str:
    return f"{RESTORE_JOB_NAME_PREFIX}{restore_point_id}-{secrets.token_hex(3)}"


def transfer_job_name(restore_point_id: UUID) -> str:
    """Unique per attempt, so a retry never meets the previous attempt's Job or key."""
    return f"{TRANSFER_JOB_NAME_PREFIX}{restore_point_id}-{secrets.token_hex(3)}"


def restore_point_id_from_name(name: str) -> UUID | None:
    """The restore point a resource belongs to, read back out of its own name.

    Reclamation prefers the id label, but resources created before that label
    existed carry only a name. These names are generated here, so parsing one is
    a second exact identifier rather than a guess; anything that does not match
    a prefix this module produces still resolves to None and is left alone.
    """
    for prefix in (PVC_NAME_PREFIX, CAPTURE_JOB_NAME_PREFIX, RESTORE_JOB_NAME_PREFIX, TRANSFER_JOB_NAME_PREFIX):
        if not name.startswith(prefix):
            continue
        try:
            return UUID(name[len(prefix) :][:_UUID_LENGTH])
        except ValueError:
            return None
    return None


def _labels(restore_point_id: UUID, agent_id: UUID, org_id: UUID) -> dict[str, str]:
    return {
        "org-id": str(org_id),
        COMPONENT_LABEL_KEY: COMPONENT_LABEL,
        AGENT_ID_LABEL_KEY: str(agent_id),
        RESTORE_POINT_ID_LABEL_KEY: str(restore_point_id),
    }


def build_restore_point_pvc(
    restore_point_id: UUID,
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    size: str,
    storage_class: str | None = None,
) -> client.V1PersistentVolumeClaim:
    return client.V1PersistentVolumeClaim(
        metadata=client.V1ObjectMeta(
            name=restore_point_resource_name(restore_point_id),
            namespace=namespace,
            labels=_labels(restore_point_id, agent_id, org_id),
        ),
        spec=client.V1PersistentVolumeClaimSpec(
            access_modes=["ReadWriteOnce"],
            storage_class_name=storage_class or None,
            resources=client.V1ResourceRequirements(requests={"storage": size}),
        ),
    )


def _volume(name: str, claim_name: str) -> client.V1Volume:
    return client.V1Volume(
        name=name,
        persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name=claim_name),
    )


def _build_job(
    *,
    job_name: str,
    restore_point_id: UUID,
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    image: str,
    env: dict[str, str],
    volumes: list[tuple[str, str, str, bool]],
    timeout_seconds: int,
    backoff_limit: int,
    image_pull_secret: str | None,
    affinity: client.V1Affinity | None = None,
    garage: GarageAccess | None = None,
) -> client.V1Job:
    labels = _labels(restore_point_id, agent_id, org_id)
    if garage is not None:
        env = {**env, ENV_S3_ENDPOINT: garage.endpoint, ENV_S3_BUCKET: garage.bucket}
    return client.V1Job(
        metadata=client.V1ObjectMeta(name=job_name, namespace=namespace, labels=labels),
        spec=client.V1JobSpec(
            backoff_limit=backoff_limit,
            active_deadline_seconds=timeout_seconds,
            ttl_seconds_after_finished=_TTL_SECONDS_AFTER_FINISHED,
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels=labels),
                spec=client.V1PodSpec(
                    restart_policy="Never",
                    affinity=affinity,
                    image_pull_secrets=(
                        [client.V1LocalObjectReference(name=image_pull_secret)] if image_pull_secret else None
                    ),
                    containers=[
                        client.V1Container(
                            name="archive",
                            image=image,
                            command=list(_ENTRYPOINT),
                            security_context=client.V1SecurityContext(run_as_user=0),
                            env=[client.V1EnvVar(name=key, value=value) for key, value in env.items()],
                            env_from=(
                                [client.V1EnvFromSource(secret_ref=client.V1SecretEnvSource(name=garage.secret_name))]
                                if garage is not None
                                else None
                            ),
                            resources=_GARAGE_JOB_RESOURCES if garage is not None else _JOB_RESOURCES,
                            volume_mounts=[
                                client.V1VolumeMount(name=name, mount_path=mount_path, read_only=read_only)
                                for name, _, mount_path, read_only in volumes
                            ],
                        )
                    ],
                    volumes=[_volume(name, claim_name) for name, claim_name, _, _ in volumes] or None,
                ),
            ),
        ),
    )


def _byte_budget(max_archive_bytes: int, limited_by_agent: bool) -> dict[str, str]:
    """The most a Job may upload, and whether the Agent's limit or Garage's free space set it."""
    budget = {ENV_MAX_ARCHIVE_BYTES: str(max_archive_bytes)}
    if not limited_by_agent:
        budget[ENV_ARCHIVE_LIMITED_BY] = LIMITED_BY_GARAGE
    return budget


def build_capture_job(
    *,
    job_name: str,
    restore_point_id: UUID,
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    image: str,
    runtime: str,
    agent_pvc: str,
    timeout_seconds: int,
    dest_pvc: str | None = None,
    garage: GarageAccess | None = None,
    dest_object: str | None = None,
    max_archive_bytes: int = 0,
    limited_by_agent: bool = True,
    image_pull_secret: str | None = None,
    beside_running_agent: bool = False,
) -> client.V1Job:
    """Archive the Agent volume into `dest_pvc`, or into `dest_object` in Garage.

    `beside_running_agent` captures while the Agent runs. The Job is placed on the Agent
    pod's node, since a ReadWriteOnce volume can only be mounted by pods on one node."""
    env = {ENV_MODE: MODE_CAPTURE, ENV_RUNTIME: runtime, ENV_SOURCE: SOURCE_MOUNT_PATH}
    volumes = [("source", agent_pvc, SOURCE_MOUNT_PATH, True)]
    if dest_object is not None:
        if garage is None or max_archive_bytes <= 0:
            raise ValueError("A capture into Garage needs its bucket access and a byte budget")
        env |= {ENV_DEST_OBJECT: dest_object, **_byte_budget(max_archive_bytes, limited_by_agent)}
    elif dest_pvc is not None:
        env[ENV_DEST] = DEST_MOUNT_PATH
        volumes.append(("dest", dest_pvc, DEST_MOUNT_PATH, False))
    else:
        raise ValueError("A capture needs a destination")
    return _build_job(
        job_name=job_name,
        restore_point_id=restore_point_id,
        agent_id=agent_id,
        org_id=org_id,
        namespace=namespace,
        image=image,
        env=env,
        volumes=volumes,
        timeout_seconds=timeout_seconds,
        backoff_limit=_CAPTURE_BACKOFF_LIMIT,
        image_pull_secret=image_pull_secret,
        affinity=_on_agent_node(agent_id) if beside_running_agent else None,
        garage=garage if dest_object is not None else None,
    )


def _on_agent_node(agent_id: UUID) -> client.V1Affinity:
    return client.V1Affinity(
        pod_affinity=client.V1PodAffinity(
            required_during_scheduling_ignored_during_execution=[
                client.V1PodAffinityTerm(
                    label_selector=client.V1LabelSelector(match_labels={"app": f"agent-{agent_id}"}),
                    topology_key="kubernetes.io/hostname",
                )
            ]
        )
    )


def build_restore_job(
    *,
    job_name: str,
    restore_point_id: UUID,
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    image: str,
    runtime: str,
    agent_pvc: str,
    timeout_seconds: int,
    backup_pvc: str | None = None,
    archive_pvc: str | None = None,
    garage: GarageAccess | None = None,
    backup_object: str | None = None,
    max_archive_bytes: int = 0,
    limited_by_agent: bool = True,
    archive_object: str | None = None,
    archive_format: str | None = None,
    archive_sha256: str | None = None,
    archive_content_bytes: int | None = None,
    image_pull_secret: str | None = None,
    recorded_owner: bool = False,
    check_fit: bool = True,
) -> client.V1Job:
    """Restore an archive from `archive_pvc` or `archive_object`, first copying the volume
    aside into `backup_pvc` or `backup_object` when either is given.

    With no backup the Job skips the pre-restore capture entirely: the archive is trusted
    to be the state the caller wants (managed-update rollback), so there is nothing to
    keep safe.
    """
    env = {ENV_MODE: MODE_RESTORE, ENV_RUNTIME: runtime, ENV_TARGET: TARGET_MOUNT_PATH}
    volumes = [("target", agent_pvc, TARGET_MOUNT_PATH, False)]
    uses_garage = backup_object is not None or archive_object is not None
    if uses_garage and garage is None:
        raise ValueError("A restore that reads or writes Garage needs its bucket access")

    if backup_object is not None:
        if max_archive_bytes <= 0:
            raise ValueError("A safety copy into Garage needs a byte budget")
        env |= {ENV_BACKUP_OBJECT: backup_object, **_byte_budget(max_archive_bytes, limited_by_agent)}
    elif backup_pvc is not None:
        env[ENV_BACKUP] = BACKUP_MOUNT_PATH
        volumes.append(("backup", backup_pvc, BACKUP_MOUNT_PATH, False))
    if recorded_owner:
        env[ENV_OWNER] = OWNER_RECORDED
    if not check_fit:
        env[ENV_FIT_CHECK] = FIT_CHECK_SKIPPED

    if archive_object is not None:
        if archive_format is None:
            raise ValueError("An archive in Garage needs its format")
        env |= {ENV_ARCHIVE_OBJECT: archive_object, ENV_ARCHIVE_FORMAT: archive_format}
        if archive_sha256:
            env[ENV_ARCHIVE_SHA256] = archive_sha256
        if archive_content_bytes is not None:
            env[ENV_ARCHIVE_CONTENT_BYTES] = str(archive_content_bytes)
    elif archive_pvc is not None:
        env[ENV_ARCHIVE] = ARCHIVE_MOUNT_PATH
        volumes.append(("archive", archive_pvc, ARCHIVE_MOUNT_PATH, True))
    else:
        raise ValueError("A restore needs an archive")

    return _build_job(
        job_name=job_name,
        restore_point_id=restore_point_id,
        agent_id=agent_id,
        org_id=org_id,
        namespace=namespace,
        image=image,
        env=env,
        volumes=volumes,
        timeout_seconds=timeout_seconds,
        backoff_limit=_RESTORE_BACKOFF_LIMIT,
        image_pull_secret=image_pull_secret,
        garage=garage if uses_garage else None,
    )


def build_transfer_job(
    *,
    job_name: str,
    restore_point_id: UUID,
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    image: str,
    archive_pvc: str,
    garage: GarageAccess,
    dest_object: str,
    max_archive_bytes: int,
    timeout_seconds: int,
    image_pull_secret: str | None = None,
) -> client.V1Job:
    """Copy the archive on `archive_pvc` into `dest_object` in Garage, unchanged.

    The volume is mounted read-only, so a failed copy leaves the archive as it was.
    """
    if max_archive_bytes <= 0:
        raise ValueError("A transfer into Garage needs a byte budget")
    return _build_job(
        job_name=job_name,
        restore_point_id=restore_point_id,
        agent_id=agent_id,
        org_id=org_id,
        namespace=namespace,
        image=image,
        env={
            ENV_MODE: MODE_TRANSFER,
            ENV_ARCHIVE: ARCHIVE_MOUNT_PATH,
            ENV_DEST_OBJECT: dest_object,
            ENV_MAX_ARCHIVE_BYTES: str(max_archive_bytes),
        },
        volumes=[("archive", archive_pvc, ARCHIVE_MOUNT_PATH, True)],
        timeout_seconds=timeout_seconds,
        backoff_limit=_RESTORE_BACKOFF_LIMIT,
        image_pull_secret=image_pull_secret,
        garage=garage,
    )


def build_job_secret(job: client.V1Job, key: JobCredentials) -> client.V1Secret:
    """The Garage key of one Job. Owned by the Job, so Kubernetes deletes it with the Job."""
    metadata = job.metadata
    if metadata is None or not metadata.name or not metadata.uid:
        raise ValueError("The Job must exist before its Secret")
    return client.V1Secret(
        metadata=client.V1ObjectMeta(
            name=job_secret_name(metadata.name),
            namespace=metadata.namespace,
            labels=dict(metadata.labels or {}),
            owner_references=[
                client.V1OwnerReference(api_version="batch/v1", kind="Job", name=metadata.name, uid=metadata.uid)
            ],
        ),
        type="Opaque",
        string_data={ENV_S3_ACCESS_KEY_ID: key.access_key, ENV_S3_SECRET_ACCESS_KEY: key.secret_key},
    )
