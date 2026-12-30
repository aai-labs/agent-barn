# Agents install their own browser; the image carries only its libraries

Status: Proposed
Date: 2026-12-09
Origin: the Agent Browser epic ([change log](../features/agent-browser/CHANGELOG.md)), requested for a developer Agent that checks features in our own dashboard

`openclaw-base` left Chromium out on purpose: web access goes through Firecrawl, Chromium with two pages measured 573MiB in a pod with a 1Gi limit, and removing it saved about 1.47GB of image, most of it Chromium itself. We partly reverse that. Every OpenClaw image now carries the shared libraries and fonts a headless Chrome loads, which measured 52MB on `node:22-bookworm-slim`, but still no browser. An Agent whose Organization turns Browser on downloads agent-browser and Chrome for Testing (about 414MB) onto its own volume at start, and must run on a size with at least a 2Gi memory limit. Without the libraries Chrome fails in today's pods on `libglib-2.0.so.0`, and Lightpanda, which runs without them, renders no CSS, so screenshots come out unstyled.

## Considered alternatives

- **Chrome in the image.** It would put the ~1.47GB back on every Agent's image for the few that use it.
- **A second, browser image per runtime.** The image per runtime is what managed updates, `pinned_runtime_image` rollback and the runtime configuration digest are built on; a second one would have to be threaded through each. With the libraries in the one image, none of them changes.
- **Lightpanda without the libraries.** It needs nothing from the image but renders no CSS, which defeats checking how a page looks.

## Decisions confirmed on 2026-12-09

- Only Organization Owners and Admins turn it on, through a new Organization Permission, `agent.browser.manage`; no Agent Access Role carries it.
- Turning it on below a 2Gi memory limit is refused, naming the size needed, rather than changing the Agent's size.
- OpenClaw only for now; Hermes is unchanged. Superseded on 2026-12-21, below.
- No per-Organization switch for Platform Administrators in the first version.

## Decisions confirmed on 2026-12-14, after review

- Turning it on below a 2Gi storage size is refused the same way, naming the storage size needed. Measured: the install takes about 440MB of the volume, and Chrome's profile and cache stay in `/tmp`, off it.
- Where the browser can go is documented, not contained, in this change; containment is left to maintainers below. The facts it rests on: Agent pods already have unrestricted egress by an earlier decision ([credential gateway](2026-09-02-credential-gateway-egress-modes.md)), and staging's tenant release installs `allow-all-egress`, so a NetworkPolicy from this repository would not narrow it there ([LiteLLM routes](2026-11-23-one-litellm-route-per-model-with-explicit-prices.md)).

## Decisions confirmed on 2026-12-15, after measuring staging

Measured from a pod in `agent-farm-staging` with the Agent image; staging's NetworkPolicies select every pod, so an Agent gets the same. The namespace has `default-deny-all`, but `allow-all-egress` allows any egress and `allow-intra-namespace` lets every pod accept any pod in the namespace. From that pod:

- The internet, every Service in the namespace (the API, gateway, memory, communications, LiteLLM, Hindsight, every Postgres, Redis, Garage, Firecrawl and its RabbitMQ, Grafana, Prometheus, Alertmanager, kube-state-metrics), another Agent's health and trigger ports, the Kubernetes API, and every node's kubelet and SSH all accept connections. Grafana's health and kube-state-metrics' `/metrics` answer without credentials; Redis runs `redis:alpine` with no password configured (not connected to).
- `169.254.169.254` times out.
- On one node (kernel 6.8), the pod runs as uid 1000 with no capabilities and unprivileged user namespaces work, which Chrome's sandbox needs; Agent pods set no security context, so the container itself runs without seccomp.

Production was not measured.

Decided:

- Browser ships in this change with the current reach, documented; it does not wait for containment, and `--allowed-domains` is not part of it.
- Containment is an egress NetworkPolicy for Agent pods, in two steps that land separately:
  1. In this repository, `helm/agentbarn-api` gets a policy selecting `agentbarn.io/component: agent` that allows only DNS, the platform services Agents call, and the internet outside private, shared, link-local and the nodes' own addresses. It lives with the application because it names the application's services and ports, which change with it, and it then reaches every environment the chart deploys to. Merged alone it changes nothing, because `allow-all-egress` still selects Agent pods.
  2. In the tenant release, `allow-all-egress` stops selecting Agent pods. That turns the first step on, and reverting it is the rollback. It must not go out before the first step is deployed in that environment, or Agents keep only DNS.
- It is not Browser-specific: it contains the Agent's own shell as well, so it gets its own ticket and pull request (AF-565).
- It does not contain an Agent on its own: Agents stay allowed to call Firecrawl, which fetches whatever URL it is given, so an Agent can have Firecrawl fetch in-cluster addresses until Firecrawl's own egress is narrowed. That, and only Prometheus reaching kube-state-metrics and Grafana, is part of removing `allow-all-egress` so each workload declares its own egress (AF-566).
- Separately ticketed: a password on Redis (AF-567), which the API and Firecrawl share and still reach after AF-566; seccomp off on Agent pods (AF-569).

## Decisions confirmed on 2026-12-21: Hermes

Measured on staging. Every Hermes Agent had a browser tool set to use Firecrawl, which our self-hosted Firecrawl cannot serve. The upstream Hermes image already carries a headless Chrome (267MB), so the reason OpenClaw Agents install their own, image size, does not apply. Hermes's own browser tools run on agent-browser, and worked with that Chrome in a throwaway pod.

- Hermes Agents get Browser through Hermes's own `browser_*` tools, not through agent-browser in the shell with instructions, as OpenClaw does, and not through Hermes's Browser Use mode, which downloaded 340MB onto the volume at first use and then could not use the image's Chrome.
- agent-browser goes into `hermes-base`, pinned to the version Hermes's tool is written against (0.26.0) rather than to OpenClaw's. Nothing installs at start.
- Hermes needs the 2Gi memory rule, not the storage rule, since nothing is installed onto the volume.
- With Browser off a Hermes Agent has no browser tool.
- A Hermes Agent's Bots get the browser tools with it.

## Consequences

- The setting is not a permission: with the libraries in every image, any OpenClaw Agent can download a browser by itself. Browser decides the memory check, the install at start and the instructions.
- Each OpenClaw Agent with Browser on spends about 440MB of its volume, hence the 2Gi storage rule.
- A Hermes Agent's Chrome is as old as its image, since it comes from upstream Hermes.
- Restore points leave the browser out, and it is reinstalled at the next start.
- Chrome follows Chrome for Testing's Stable at each start rather than a pinned build, so an Agent's Chrome is as old as its last start; Chrome for Testing publishes no checksums to pin against.
- Until the Agent egress policy is on, a page the Agent opens can reach whatever the pod can, which on staging is every Service in the namespace, other Agents, the Kubernetes API and the nodes. A NetworkPolicy cannot reach the pod's own loopback in any case. Chrome's sandbox was confirmed on in a pod shaped like an Agent's in k3d; on staging its prerequisites were confirmed on one node ([Security](../features/agent-browser.md#security)).

## For maintainers to confirm

- Whether 52MB more on every OpenClaw image is acceptable for Agents that never use a browser. _Not established; to confirm._
- Whether the 2Gi minimum is enough with the gateway's own heap under real use. The 573MiB figure is for two pages; heavier apps are not measured.
- Whether an Agent with Browser off downloading a browser by itself is acceptable, or should later be prevented.
- Until the Agent egress policy is on, whether Browser may be turned on beyond the trusted dashboard case. _Not decided._
- Whether the public cluster's network plugin enforces NetworkPolicies; Talos's default does not. _Not checked._
- Whether production allows unprivileged user namespaces, which Chrome's sandbox needs, and whether its pods show agent-browser signs of a container, which make it turn the sandbox off by itself ([Security](../features/agent-browser.md#security)). _Checked on staging only._
- Whether the npm package and Chrome should be pinned by hash rather than by version and by Chrome for Testing's Stable. _Raised in review; not decided._
