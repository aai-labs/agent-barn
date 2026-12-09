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

## Consequences

- The setting is not a permission: with the libraries in every image, any OpenClaw Agent can download a browser by itself. Browser decides the memory check, the install at start and the instructions.
- Each Agent with Browser on spends about 440MB of its volume, which the default 1Gi storage size may not hold beside its own files.
- Restore points leave the browser out, and it is reinstalled at the next start.

## For maintainers to confirm

- Whether 52MB more on every OpenClaw image is acceptable for Agents that never use a browser. _Not established; to confirm._
- Whether the 2Gi minimum is enough with the gateway's own heap under real use. The 573MiB figure is for two pages; heavier apps are not measured.
- Whether an Agent with Browser off downloading a browser by itself is acceptable, or should later be prevented.
