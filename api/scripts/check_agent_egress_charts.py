"""Render the Agent egress NetworkPolicy and check it against the Services Agents call.

The policy allows pods by label and container port, while Agents are configured with
Service URLs. A port or label that drifts from its Service would refuse an Agent's
calls only once the policy is enforced, so each allowed target is matched against the
Service behind the URL the API gives Agents, in this chart and in the LiteLLM and
Firecrawl charts. The URLs are read from the API's rendered environment, not rebuilt
here, so one that no longer names its Service's port fails too.
"""

import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[2]
HELM = "helm"
RELEASE = "agentbarn-api"
POLICY = f"{RELEASE}-agent-egress"
API_VALUES = yaml.safe_load((ROOT / "helm/agentbarn-api/values.yaml").read_text())
REFUSED_RANGES = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "169.254.0.0/16"]

REQUIRED_API_VALUES = [
    "dbConnectionUrl=postgresql://test:test@postgres/test",
    "secretSigningKey=test",
    "platformAdminCredentials=test@example.com:Test1234",
    "agentTokenEncryptionKey=test",
    "environment=test",
    "webAppUrl=http://ui.test",
    "organizationLlmBudgets.defaultOrganizationUsd=100",
    "organizationLlmBudgets.defaultAgentUsd=25",
    "registry.server=registry.test",
    "registry.username=test",
    "registry.password=test",
    "kubeconfigB64=Zml4dHVyZQ==",
    "image.tag=test",
]
# The API settings holding the addresses Agents get, by the chart that serves them
# (api/domains/agents/service.py writes them into the Agent's Secret).
API_URLS = ["ARTIFACT_RUNTIME_BASE_URL", "WORKFLOW_RUNTIME_BASE_URL", "INGEST_BASE_URL"]
COMPONENT_URLS = ["CREDENTIAL_GATEWAY_BASE_URL", "MEMORY_BASE_URL", "COMMUNICATIONS_BASE_URL"]
MEMORY_ON = ["memory.enabled=true", "memory.litellmKeyHashes=test", "memory.litellmActiveKeyHash=test"]


def helm_template(release: str, chart: str, values: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [HELM, "template", release, str(ROOT / chart), *(part for value in values for part in ("--set", value))],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def render(release: str, chart: str, values: list[str]) -> list[dict[str, Any]]:
    result = helm_template(release, chart, values)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def render_api(*values: str) -> list[dict[str, Any]]:
    return render(RELEASE, "helm/agentbarn-api", [*REQUIRED_API_VALUES, *values])


def find(documents: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any] | None:
    return next((d for d in documents if d["kind"] == kind and d["metadata"]["name"] == name), None)


def policy(documents: list[dict[str, Any]]) -> dict[str, Any]:
    found = find(documents, "NetworkPolicy", POLICY)
    assert found is not None, f"{POLICY} is not rendered"
    return found


def pod_rules(found: dict[str, Any]) -> list[tuple[dict[str, str], set[tuple[str, int]]]]:
    """The rules that allow pods in the policy's own namespace: their labels and ports."""
    rules = []
    for rule in found["spec"]["egress"]:
        (peer,) = rule["to"]
        if set(peer) == {"podSelector"}:
            ports = {(port["protocol"], port["port"]) for port in rule["ports"]}
            rules.append((peer["podSelector"]["matchLabels"], ports))
    return rules


def internet_rule(found: dict[str, Any]) -> dict[str, Any]:
    (rule,) = [rule for rule in found["spec"]["egress"] if "ipBlock" in rule["to"][0]]
    assert "ports" not in rule, "the internet rule must not be limited to some ports"
    return rule["to"][0]["ipBlock"]


def allows(found: dict[str, Any], pod_labels: dict[str, str], port: int) -> bool:
    """Whether a pod carrying `pod_labels` is allowed on TCP `port` by some pod rule."""
    return any(labels.items() <= pod_labels.items() and ("TCP", port) in ports for labels, ports in pod_rules(found))


def api_environment(documents: list[dict[str, Any]]) -> dict[str, str]:
    """The API container's settings: the chart's Secret, then the variables that override it."""
    deployment = find(documents, "Deployment", RELEASE)
    assert deployment is not None, f"no Deployment {RELEASE}"
    (container,) = [c for c in deployment["spec"]["template"]["spec"]["containers"] if c["name"] == "api"]
    environment: dict[str, str] = {}
    for source in container.get("envFrom", []):
        secret = find(documents, "Secret", source.get("secretRef", {}).get("name", ""))
        environment |= (secret or {}).get("stringData", {})
    return environment | {entry["name"]: entry["value"] for entry in container["env"] if "value" in entry}


def service_target(documents: list[dict[str, Any]], url: str) -> tuple[dict[str, str], int]:
    """The selector and container port of the Service an in-namespace URL names."""
    parts = urlsplit(url)
    service = find(documents, "Service", parts.hostname or "")
    assert service is not None, f"no Service named by {url}"
    ports = [port for port in service["spec"]["ports"] if port["port"] == parts.port]
    assert ports, f"{url} names a port Service {parts.hostname} does not serve"
    (port,) = ports
    selector = service["spec"]["selector"]
    target = port.get("targetPort", port["port"])
    if isinstance(target, str):
        # A named port: the number is on the container of the pods the Service selects.
        (target,) = [
            container_port["containerPort"]
            for workload in documents
            if workload["kind"] == "Deployment"
            and selector.items() <= workload["spec"]["template"]["metadata"]["labels"].items()
            for container in workload["spec"]["template"]["spec"]["containers"]
            for container_port in container.get("ports", [])
            if container_port.get("name") == target
        ]
    return selector, int(target)


def check_selection_and_dns(found: dict[str, Any]) -> None:
    assert found["spec"]["podSelector"] == {"matchLabels": {"agentbarn.io/component": "agent"}}
    assert found["spec"]["policyTypes"] == ["Egress"]
    dns = [rule for rule in found["spec"]["egress"] if "namespaceSelector" in rule["to"][0]]
    assert dns == [
        {
            "to": [
                {
                    "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                    "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                }
            ],
            "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
        }
    ], dns


def check_platform_services(documents: list[dict[str, Any]], found: dict[str, Any]) -> None:
    """Every URL the API hands Agents for this chart's services is allowed, and nothing else."""
    environment = api_environment(documents)
    # The API image listens on fixed ports, whatever the chart's values say.
    listening = {int(port) for port in re.findall(r"--port (\d+)", (ROOT / "api/start.sh").read_text())}
    allowed = set()
    for name in [*API_URLS, *COMPONENT_URLS]:
        url = environment[name]
        selector, port = service_target(documents, url)
        assert allows(found, selector, port), f"Agents cannot reach {name} {url} (pods {selector}, port {port})"
        assert name not in API_URLS or port in listening, (
            f"{name} {url} reaches port {port}, not served by api/start.sh"
        )
        allowed.add((frozenset(selector.items()), port))
    # Only Hindsight calls the memory runtime settings listener.
    api_selector, _ = service_target(documents, environment["ARTIFACT_RUNTIME_BASE_URL"])
    assert not allows(found, api_selector, 8004), "Agents must not reach the API's port 8004"
    for labels, ports in pod_rules(found):
        if labels.get("app.kubernetes.io/name") != "agentbarn-api":
            continue
        for _, port in ports:
            assert (frozenset(labels.items()), port) in allowed, f"unexpected rule for {labels} port {port}"


def check_other_charts(environment: dict[str, str], found: dict[str, Any]) -> None:
    """LiteLLM and Firecrawl, from their own charts, behind the URLs Agents get."""
    litellm = render("litellm", "helm/litellm", ["masterKey=test", "saltKey=test", "databaseUrl=postgresql://t"])
    firecrawl = render(
        "firecrawl",
        "helm/firecrawl",
        ["testApiKey=test", "postgres.user=test", "postgres.password=test", "postgres.db=test"],
    )
    for documents, url, values in (
        (litellm, environment["AGENT_LITELLM_BASE_URL"], API_VALUES["agentEgress"]["litellm"]),
        (firecrawl, environment["AGENT_FIRECRAWL_BASE_URL"], API_VALUES["agentEgress"]["firecrawl"]),
    ):
        selector, port = service_target(documents, url)
        assert port == values["port"], f"{url} reaches port {port}, agentEgress allows {values['port']}"
        assert values["podLabels"].items() <= selector.items(), f"{url} selects {selector}, not {values['podLabels']}"
        assert allows(found, selector, port), f"Agents cannot reach {url}"


def check_internet(found: dict[str, Any], node_addresses: list[str]) -> None:
    block = internet_rule(found)
    assert block == {"cidr": "0.0.0.0/0", "except": REFUSED_RANGES + node_addresses}, block


def check_switches() -> None:
    assert find(render_api("agentEgress.enabled=false"), "NetworkPolicy", POLICY) is None
    without = policy(render_api("gateway.enabled=false", "communications.enabled=false"))
    components = {labels.get("app.kubernetes.io/component") for labels, _ in pod_rules(without)}
    assert components.isdisjoint({"gateway", "communications", "memory"}), components


def check_node_addresses() -> None:
    check_internet(
        policy(render_api(r"agentEgress.nodeAddresses=88.198.35.47\, 46.4.0.0/16\,")),
        ["88.198.35.47/32", "46.4.0.0/16"],
    )
    check_internet(policy(render_api("agentEgress.nodeAddresses={138.201.9.251}")), ["138.201.9.251/32"])
    check_internet(
        policy(render_api(r"agentEgress.nodeAddresses=255.249.199.99/32\,1.0.0.0/8\,203.0.113.0/29")),
        ["255.249.199.99/32", "1.0.0.0/8", "203.0.113.0/29"],
    )
    for invalid in (
        "fe80::1",
        "node-1",
        "999.0.0.1",
        "256.0.0.1",
        "203.0.113.256",
        "203.0.113.01",
        "203.0.113",
        "203.0.113.1/33",
        "203.0.113.1/99",
        "203.0.113.1/0",
        "203.0.113.1/",
    ):
        result = helm_template(
            RELEASE, "helm/agentbarn-api", [*REQUIRED_API_VALUES, f"agentEgress.nodeAddresses={invalid}"]
        )
        assert result.returncode and "is not an IPv4 address or CIDR" in result.stderr, result.stderr


def main() -> None:
    documents = render_api(*MEMORY_ON)
    found = policy(documents)
    check_selection_and_dns(found)
    check_platform_services(documents, found)
    check_other_charts(api_environment(documents), found)
    check_internet(found, [])
    check_switches()
    check_node_addresses()
    print("Agent egress chart checks passed")


if __name__ == "__main__":
    main()
