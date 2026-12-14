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
- OpenClaw only for now; Hermes is unchanged.
- No per-Organization switch for Platform Administrators in the first version.

## Decisions confirmed on 2026-12-14, after review

- Turning it on below a 2Gi storage size is refused the same way, naming the storage size needed. Measured: the install takes about 440MB of the volume, and Chrome's profile and cache stay in `/tmp`, off it.
- Where the browser can go is documented, not contained, in this change; containment is left to maintainers below. The facts it rests on: Agent pods already have unrestricted egress by an earlier decision ([credential gateway](2026-09-02-credential-gateway-egress-modes.md)), and staging's tenant release installs `allow-all-egress`, so a NetworkPolicy from this repository would not narrow it there ([LiteLLM routes](2026-11-23-one-litellm-route-per-model-with-explicit-prices.md)).

## Consequences

- The setting is not a permission: with the libraries in every image, any OpenClaw Agent can download a browser by itself. Browser decides the memory check, the install at start and the instructions.
- Each Agent with Browser on spends about 440MB of its volume, hence the 2Gi storage rule.
- Restore points leave the browser out, and it is reinstalled at the next start.
- Chrome follows Chrome for Testing's Stable at each start rather than a pinned build, so an Agent's Chrome is as old as its last start; Chrome for Testing publishes no checksums to pin against.
- A page the Agent opens can reach whatever the pod can, in-cluster and link-local addresses included. Chrome's sandbox was confirmed on in a pod shaped like an Agent's in k3d, not on a deployed cluster ([Security](../features/agent-browser.md#security)).

## For maintainers to confirm

- Whether 52MB more on every OpenClaw image is acceptable for Agents that never use a browser. _Not established; to confirm._
- Whether the 2Gi minimum is enough with the gateway's own heap under real use. The 573MiB figure is for two pages; heavier apps are not measured.
- Whether an Agent with Browser off downloading a browser by itself is acceptable, or should later be prevented.
- How to contain where a browser can go: an egress policy for Agent pods denying private, link-local and metadata ranges (which needs staging's `allow-all-egress` changed), a filtering proxy, or `--allowed-domains` for Agents whose sites are known. Until then, whether Browser may be turned on beyond the trusted dashboard case. _Raised in review on 2026-12-14; not decided._
- Whether deployed clusters allow unprivileged user namespaces, which Chrome's sandbox needs there. _Not checked._
- Whether the npm package and Chrome should be pinned by hash rather than by version and by Chrome for Testing's Stable. _Raised in review; not decided._
