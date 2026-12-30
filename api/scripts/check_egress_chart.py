"""Render the API chart and check how it deploys the egress proxy.

Every Agent in Watch mode reaches the internet through this pod, so it has to be reachable
on the port the process listens on, keep its open connections through a rollout, and hold
no more access than it needs.
"""

import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
PROCESS = ROOT / "api/egress_main.py"
CHART = ROOT / "helm/agentbarn-api"
NAME = "agentbarn-api-egress"
STATUS_PORT_NAME = "egress-status"
COMMAND = ["python", "-m", "api.egress_main"]
MIN_DRAIN_SECONDS = 30
MIN_STOP_SECONDS = 10
MIN_LIVENESS_TIMEOUT_SECONDS = 5
VALUES = {
    "dbConnectionUrl": "postgresql://test:test@postgres/test",
    "secretSigningKey": "test",
    "platformAdminCredentials": "test@example.com:Test1234",
    "agentTokenEncryptionKey": "test",
    "environment": "test",
    "webAppUrl": "http://ui.test",
    "ingestBaseUrl": "http://ingest.test",
    "organizationLlmBudgets.defaultOrganizationUsd": "100",
    "organizationLlmBudgets.defaultAgentUsd": "25",
    "registry.server": "registry.test",
    "registry.username": "test",
    "registry.password": "test",
    "kubeconfigB64": "Zml4dHVyZQ==",
}


def port(name: str) -> int:
    match = re.search(rf"^{name} = (\d+)$", PROCESS.read_text(encoding="utf-8"), re.MULTILINE)
    assert match, f"{PROCESS.name} sets no {name}"
    return int(match[1])


def render(**overrides: str) -> list[dict[str, Any]]:
    settings = [f"--set={key}={value}" for key, value in {**VALUES, **overrides}.items()]
    result = subprocess.run(
        ["helm", "template", "agentbarn-api", str(CHART), *settings], check=False, capture_output=True, text=True
    )
    if result.returncode:
        raise RuntimeError(result.stderr)
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def find(documents: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any]:
    return next(d for d in documents if d["kind"] == kind and d["metadata"]["name"] == name)


def check_process(pod: dict[str, Any], container: dict[str, Any], api: dict[str, Any]) -> None:
    assert container["command"] == COMMAND, f"the proxy is started with {container['command']}"
    assert container["image"] == api["image"], "the proxy does not run the API's image"
    assert container["envFrom"] == [{"secretRef": {"name": "agentbarn-api"}}], (
        "the proxy loads something other than the shared Secret"
    )
    assert "env" not in container, "the proxy needs a setting of its own"
    assert "volumes" not in pod, "the proxy mounts a volume"


def check_access(pod: dict[str, Any], container: dict[str, Any]) -> None:
    assert pod["automountServiceAccountToken"] is False, "the proxy holds a Kubernetes token"
    assert pod["securityContext"]["runAsNonRoot"] is True, "the proxy may run as root"
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }, f"the proxy container's permissions are {container['securityContext']}"


def check_ports(documents: list[dict[str, Any]], pod_labels: dict[str, str], container: dict[str, Any]) -> None:
    ports = {entry["name"]: entry["containerPort"] for entry in container["ports"]}
    assert ports.get(STATUS_PORT_NAME) == port("STATUS_PORT"), (
        f"Prometheus finds the proxy by its {STATUS_PORT_NAME} port (helm/monitoring/values.yaml), the pod has {ports}"
    )
    for name in ("readinessProbe", "livenessProbe"):
        probe = container[name]["httpGet"]
        assert probe["path"] == "/health" and ports.get(probe["port"]) == port("STATUS_PORT"), f"{name} checks {probe}"
    assert container["livenessProbe"]["timeoutSeconds"] >= MIN_LIVENESS_TIMEOUT_SECONDS, (
        "a busy proxy would be restarted, which ends every connection it carries"
    )

    reaching = [
        service
        for service in documents
        if service["kind"] == "Service" and service["spec"]["selector"].items() <= pod_labels.items()
    ]
    assert [service["metadata"]["name"] for service in reaching] == [NAME], (
        f"the proxy's pod is behind {[service['metadata']['name'] for service in reaching]}"
    )
    (service,) = reaching
    assert service["spec"]["type"] == "ClusterIP", "the proxy is reachable from outside the cluster"
    exposed = [(entry["port"], ports.get(entry["targetPort"])) for entry in service["spec"]["ports"]]
    assert exposed == [(port("PROXY_PORT"), port("PROXY_PORT"))], f"the Service exposes {exposed}"


def check_rollout(pod: dict[str, Any], container: dict[str, Any]) -> None:
    program, seconds = container["lifecycle"]["preStop"]["exec"]["command"]
    assert program == "sleep" and int(seconds) >= MIN_DRAIN_SECONDS, (
        f"a replaced pod keeps its connections for {seconds}s, need at least {MIN_DRAIN_SECONDS}s"
    )
    assert pod["terminationGracePeriodSeconds"] >= int(seconds) + MIN_STOP_SECONDS, (
        "the pod is killed before it can reset the connections it still holds"
    )


def main() -> None:
    for drain in ({}, {"egress.drainSeconds": "120"}):
        documents = render(**drain)
        template = find(documents, "Deployment", NAME)["spec"]["template"]
        pod = template["spec"]
        (container,) = pod["containers"]
        api = find(documents, "Deployment", "agentbarn-api")["spec"]["template"]["spec"]
        check_process(pod, container, next(c for c in api["containers"] if c["name"] == "api"))
        check_access(pod, container)
        check_ports(documents, template["metadata"]["labels"], container)
        check_rollout(pod, container)

    left = [d["kind"] for d in render(**{"egress.enabled": "false"}) if d["metadata"]["name"] == NAME]
    assert not left, f"the proxy is off, but the chart still renders its {left}"
    print("Egress proxy chart checked")


if __name__ == "__main__":
    main()
