import re
from collections.abc import Sequence
from uuid import UUID

from kubernetes import client

from api.domains.agents.models import BOT_TRIGGER_BASE_PORT
from api.domains.communications.plugins.agentbarn_telegram import RUNTIME_WEBHOOK_PORT

_NON_LABEL_CHARS = re.compile(r"[^a-z0-9]+")
BOT_SECRET_ROOT = "/run/agentbarn/bots"
BOT_CONFIG_ROOT = "/app/bots"

_MIB = 1024**2
_GIB = 1024**3

# The `fix-pvc-owner` init container's own resources, fixed at what every agent ran with
# before Agent Sizes. It must carry a block: without one the namespace LimitRange fills in
# its default (512Mi / 2Gi), and a pod is charged the larger of its containers added up and
# its biggest init container, so an unset block would make every agent cost more than its
# size. It does not follow the size because it only runs `chown` for a moment; a size below
# this one is still charged this much while it starts.
INIT_CONTAINER_RESOURCES = client.V1ResourceRequirements(
    requests={"memory": "320Mi", "cpu": "50m"},
    limits={"memory": "1Gi", "cpu": "500m"},
)


def slack_bot_policy(settings: dict) -> str:
    """Which Slack bots the Agent answers: off, open, or allowlist when it lists any."""
    policy = settings.get("bot_policy", "off")
    if policy == "allowlist" and not settings.get("allowed_bot_ids"):
        return "off"
    return policy


def _memory_quantity(value: int) -> str:
    """Bytes the way the manifests have always written them: Gi or Mi when whole."""
    if value % _GIB == 0:
        return f"{value // _GIB}Gi"
    if value % _MIB == 0:
        return f"{value // _MIB}Mi"
    return str(value)


def container_resources(
    *,
    cpu_request_millicores: int,
    cpu_limit_millicores: int,
    memory_request_bytes: int,
    memory_limit_bytes: int,
) -> client.V1ResourceRequirements:
    """An Agent Size as the agent container's resources block.

    Written in the same units the builders used before sizes existed, so the default size
    renders the identical pod spec (320Mi / 50m requests, 1Gi / 500m limits).
    """
    return client.V1ResourceRequirements(
        requests={"memory": _memory_quantity(memory_request_bytes), "cpu": f"{cpu_request_millicores}m"},
        limits={"memory": _memory_quantity(memory_limit_bytes), "cpu": f"{cpu_limit_millicores}m"},
    )


def _resource_name(agent_id: UUID) -> str:
    return f"agent-{agent_id}"


def _name_slug_label(name: str, fallback_id: UUID) -> str:
    """Slugify a display name into a valid k8s label value (63 chars, alnum
    edges); falls back to the given id so the label is never empty."""
    slug = _NON_LABEL_CHARS.sub("-", name.lower()).strip("-")[:63].strip("-")
    return slug or str(fallback_id)


def bot_mounts(bot_ids: Sequence[UUID]) -> list[client.V1VolumeMount]:
    mounts = []
    for bot_id in bot_ids:
        mounts.append(
            client.V1VolumeMount(name=f"bot-{bot_id}-secret", mount_path=f"{BOT_SECRET_ROOT}/{bot_id}", read_only=True)
        )
        mounts.append(
            client.V1VolumeMount(name=f"bot-{bot_id}-config", mount_path=f"{BOT_CONFIG_ROOT}/{bot_id}", read_only=True)
        )
    return mounts


def bot_volumes(bot_ids: Sequence[UUID]) -> list[client.V1Volume]:
    volumes = []
    for bot_id in bot_ids:
        resource = _resource_name(bot_id)
        volumes.append(
            client.V1Volume(
                name=f"bot-{bot_id}-secret",
                secret=client.V1SecretVolumeSource(secret_name=resource, optional=True, default_mode=0o444),
            )
        )
        volumes.append(
            client.V1Volume(
                name=f"bot-{bot_id}-config",
                config_map=client.V1ConfigMapVolumeSource(name=resource, optional=True),
            )
        )
    return volumes


def _setting_ids(settings: dict, key: str) -> list[str]:
    """A Connection's ID-list setting as strings, without blanks."""
    return [str(value) for value in settings.get(key) or [] if str(value)]


def _labels(agent_id: UUID, org_id: UUID, runtime: str = "") -> dict[str, str]:
    # agentbarn.io/component is the stable selector shared by every agent's
    # resources (Deployment/Service selectors keep matching on "app" only);
    # the monitoring stack discovers all agent Services through it.
    #
    # agentbarn.io/runtime is what makes container memory series actionable:
    # joined onto kube_pod_labels it separates Hermes from OpenClaw, which need
    # different diagnoses at the same RSS -- an OpenClaw pod near 1Gi is usually
    # V8 filling the heap its cgroup limit permits, which a lower limit fixes on
    # its own, while a Hermes pod there is holding that much for real. Without
    # this label the two are indistinguishable. Omitted when unset so callers
    # that don't supply it keep their existing label set exactly.
    labels = {
        "app": _resource_name(agent_id),
        "org-id": str(org_id),
        "agentbarn.io/component": "agent",
    }
    if runtime:
        labels["agentbarn.io/runtime"] = runtime
    return labels


def build_pvc(
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    storage_class: str | None = None,
    runtime: str = "",
    *,
    storage: str,
) -> client.V1PersistentVolumeClaim:
    """The Agent's volume, asking for `storage` (a quantity such as "20Gi").

    Kubernetes only reads the request when it creates the claim; enlarging an existing one
    is a separate patch, `KubernetesClient.resize_pvc`.
    """
    return client.V1PersistentVolumeClaim(
        metadata=client.V1ObjectMeta(
            name=_resource_name(agent_id),
            namespace=namespace,
            labels=_labels(agent_id, org_id, runtime),
        ),
        spec=client.V1PersistentVolumeClaimSpec(
            access_modes=["ReadWriteOnce"],
            # None omits the field so the cluster default StorageClass applies.
            storage_class_name=storage_class or None,
            resources=client.V1ResourceRequirements(
                requests={"storage": storage},
            ),
        ),
    )


def build_service(
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    include_webhook_port: bool = False,
    include_telegram_webhook_port: bool = False,
    org_name: str = "",
    agent_name: str = "",
    runtime: str = "",
    bot_slots: Sequence[int] = (),
) -> client.V1Service:
    ports = [
        client.V1ServicePort(port=80, target_port=8080, name="gateway"),
        client.V1ServicePort(port=8081, target_port=8081, name="healthz"),
        client.V1ServicePort(port=8082, target_port=8082, name="triggers"),
    ]
    if include_webhook_port:
        ports.append(client.V1ServicePort(port=3978, target_port=3978, name="webhook"))
    if include_telegram_webhook_port:
        # Agent Barn Telegram forwards linked users' updates here; ClusterIP only.
        ports.append(
            client.V1ServicePort(port=RUNTIME_WEBHOOK_PORT, target_port=RUNTIME_WEBHOOK_PORT, name="tg-webhook")
        )
    for slot in bot_slots:
        port = BOT_TRIGGER_BASE_PORT + slot
        ports.append(client.V1ServicePort(port=port, target_port=port, name=f"trg-{slot}"))
    return client.V1Service(
        metadata=client.V1ObjectMeta(
            name=_resource_name(agent_id),
            namespace=namespace,
            # The Service carries the org-name and agent-name slugs because
            # Prometheus relabels them onto every scraped series (agent job in
            # helm/monitoring) — they give every pod generation of an agent a
            # stable, human-readable identity on dashboards.
            labels={
                **_labels(agent_id, org_id, runtime),
                "org-name": _name_slug_label(org_name, org_id),
                "agent-name": _name_slug_label(agent_name, agent_id),
            },
        ),
        spec=client.V1ServiceSpec(
            selector={"app": _resource_name(agent_id)},
            ports=ports,
        ),
    )
