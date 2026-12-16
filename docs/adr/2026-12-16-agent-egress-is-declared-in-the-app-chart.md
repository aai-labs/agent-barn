# Agent egress is declared in the application chart

Status: Accepted
Date: 2026-12-16
Origin: [AF-565](https://aai-labs.atlassian.net/browse/AF-565); the [Agent Browser ADR](2026-12-09-agents-install-their-own-browser.md)

Agent pods could connect to almost everything in their cluster. The application chart now declares a NetworkPolicy for Agent pods that allows DNS, the platform services Agents call, and the internet outside private ranges and the nodes' own addresses, and the tenant release stops giving Agent pods its allow-all egress. The Agent's shell already had this reach; the Agent Browser makes it worse, because a web page can steer the browser to these addresses. Internet access stays unrestricted, as the [credential gateway ADR](2026-09-02-credential-gateway-egress-modes.md) keeps it. Current behavior is in [runtime and deployment](../architecture/runtime-and-deployment.md#agent-network-egress); rollout and rollback are in [operations](../guidelines/operations.md#agent-egress).

## Evidence at the time

Measured on staging on 2026-12-15 from a pod running the Agent image (staging's namespace policies select every pod, so it matched an Agent):

- `agent-farm-staging` had `default-deny-all`, `allow-all-egress` (`podSelector: {}`, `egress: [{}]`), `allow-dns-egress`, `allow-from-ingress`, `allow-from-monitoring`, `allow-intra-namespace` and `garage`. All but `garage` come from the tenant release `tenant-agent-farm-staging`, outside this repository. `allow-all-egress` undoes the egress half of `default-deny-all`.
- The pod reached the internet; every Service in the namespace (the API on 8000, 8001 and 8004, the gateway, memory, communications, the UI, LiteLLM, Hindsight, every PostgreSQL, Redis, Garage, Firecrawl with its Playwright and RabbitMQ, Grafana, Prometheus, Alertmanager, kube-state-metrics); other Agents' health and trigger ports; the Kubernetes API; and every node's kubelet (10250) and SSH (22). Only `169.254.169.254` timed out.
- Node hostnames such as `ubuntu-2404-88-198-35-47` suggest the nodes also have public addresses, which an internet rule would otherwise allow.

## Decision

Two steps, landing separately and in this order:

1. **This repository.** `helm/agentbarn-api` renders `<release>-agent-egress`, selecting `agentbarn.io/component: agent`, `policyTypes: [Egress]`. It allows DNS to `kube-dns`; the API (8000 and the ingest port), gateway (8003), memory (8003) and communications (8002) by this release's pod labels; LiteLLM (4000) and Firecrawl's API (3002) by their charts' pod labels; and `0.0.0.0/0` except `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10`, `169.254.0.0/16` and the per-environment `agentEgress.nodeAddresses`. `agentEgress.enabled` turns it off. Kubernetes allows a connection if any policy selecting the pod allows it, so while `allow-all-egress` selects Agent pods this policy changes nothing.
2. **Tenant release (infra).** `allow-all-egress` stops selecting Agent pods (`agentbarn.io/component NotIn [agent]`). That switches step 1 on; reverting it is the rollback. It must not go out in an environment before step 1 is deployed there, or Agents keep only DNS.

The list of services comes from the addresses the API gives Agents (`api/core/config.py`, the chart's values and the Agent Secret written in `api/domains/agents/service.py`). Port 8004 is left out: only Hindsight calls it.

## Consequences

- A platform service Agents must call needs a rule in this policy; otherwise Agents cannot reach it once step 2 is out. `make check-agent-egress` ties each rule to the Service behind the address Agents are given, so a changed port or label fails CI.
- Pointing `agentLitellmBaseUrl` or `agentFirecrawlBaseUrl` at another in-cluster service means changing `agentEgress.litellm` or `agentEgress.firecrawl` with it.
- The nodes' public addresses are refused only where the environment lists them in `agentEgress.nodeAddresses`.
- The policy is enforced only by a network plugin that implements NetworkPolicy. k3s's embedded controller does; Talos's default does not (AF-565).
- Where no policy like `allow-all-egress` selects Agent pods, deploying step 1 restricts them at once.
- Restore point Jobs (`agentbarn.io/component: restore-point`) are not Agent pods and are not selected.

## Known gaps

- **Firecrawl fetches for Agents.** Agents may call `firecrawl:3002`, and Firecrawl fetches whatever URL it is given, so an Agent can still have it fetch in-cluster addresses until Firecrawl's own egress is narrowed in [AF-566](https://aai-labs.atlassian.net/browse/AF-566).
- **Loopback.** A NetworkPolicy cannot block connections to the pod's own loopback, so anything listening on `127.0.0.1` inside the pod stays reachable from the Agent's shell and browser.
- **IPv4 only.** The internet rule names IPv4 ranges. Staging's pods had IPv4 addresses only on 2026-12-16; in a dual-stack cluster Agents' IPv6 traffic would be refused.

## Verified at decision time

In local k3d (k3s v1.31.5, whose embedded controller enforces policies) on 2026-12-16, with the rendered policy unchanged: a pod labelled as an Agent, on the Hermes image, reached DNS, each allowed service by its production labels and port, and the internet. It was refused the API's 8004, another port on the gateway, Redis, PostgreSQL, Hindsight, Garage, the UI, Firecrawl's RabbitMQ and Playwright, another Agent's 8081 and 8082, the Kubernetes API, the node's kubelet and API server, the Docker host, the metadata address and an address listed as a node address. A pod that is not an Agent kept every destination. A Hermes Agent created through the API, with the same rules applied to it and its addresses pointed at relays labelled as the production pods, chatted through Communications and LiteLLM, searched through a real Firecrawl, called an MCP server through the gateway, published an artifact, wrote Tasks and telemetry through ingest, and reached the memory gateway.

## Not verified at decision time

- Staging and the public cluster: whether their network plugins enforce NetworkPolicies, and the reach probe and a real Agent once step 2 is out. These are part of AF-565's done criteria.
- Memory end to end: locally the memory gateway refused for its own spend check before calling Hindsight, so only the Agent-to-gateway hop was shown.
- The Agent Browser: the local test Agent ran an image without it.

## Open for maintainers

- Why the policy lives in the application chart rather than in the tenant release beyond what is recorded above, and whether other options were weighed. The follow-up AF-566 applies the same approach to each workload.
- The nodes' public addresses per environment, including the control plane's, which the staging probe account could not list.
