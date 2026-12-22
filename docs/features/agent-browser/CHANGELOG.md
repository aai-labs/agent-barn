# Agent Browser — change log

Status: Active
Epic: Agent Browser (requested 2026-12-09; AF-538, Hermes AF-602)
Related context: [Agent Browser](../agent-browser.md), [Agent Sizes](../agent-sizes.md), [runtime and deployment](../../architecture/runtime-and-deployment.md), [ADR (proposed)](../../adr/2026-12-09-agents-install-their-own-browser.md), [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md)

An Organization turns Browser on for an Agent; at its next start an OpenClaw Agent gets agent-browser and Chrome for Testing on its volume and is told how to use them, and a Hermes Agent gets Hermes's own browser tools on its image's Chrome. The first user is a developer Agent that checks features in our own dashboard.

## Current state

- Delivered (PR #481, on staging): the Chrome libraries in `openclaw-base` 0.7.10; the per-Agent setting with `agent.browser.manage`, the 2Gi memory and storage rules, `pending_browser` and its audit Event; the background install, kept current at each start, and the `AGENTS.md` section; the Browser tile.
- In transition: Hermes (AF-602), on branch `AF-602-hermes-browser`, not merged.
- Next: merge AF-602; then on staging turn Browser on for a Hermes Agent and check a screenshot through chat, a Bot browsing at the same time, and that an Agent with Browser off has no browser tool.
- Blockers: the ADR is Proposed until maintainers confirm the points it lists. Egress containment is decided and follows separately.

## Changes

### 2026-12-21 — Browser for Hermes (AF-602) — branch `AF-602-hermes-browser`

- Found on staging: every Hermes Agent had a browser tool that could not work, because our self-hosted Firecrawl has no browser backend; the Hermes image already carried a headless Chrome, although `hermes-base/Dockerfile` said it did not and its smoke test looked in the wrong place.
- Measured in a throwaway pod: Hermes's own `browser_*` tools opened, read, clicked and captured pages with that Chrome and agent-browser 0.26.0 and 0.45.0, sandbox on, about 500MiB for the browser. Hermes's default Browser Use mode downloaded 340MB onto the volume and then failed.
- Decided with the user: Hermes's own tools; agent-browser in the image at Hermes's version; the memory rule but not the storage rule; no browser tool with Browser off; Bots get the tools with their parent.
- Changed: `hermes-base` 0.2.16 (agent-browser, the Chrome link, Chrome hidden by default, real-page image test); the API accepts Browser for Hermes and writes its config and env; the Firecrawl browser override is gone; the Browser tile. No migration.
- Not verified yet: the built image (no Docker where this was written; CI builds and tests it), and the staging check above.

### 2026-12-15 — Egress decision for PR #481 — branch `agent-browser-setting`

- Measured on staging from a pod with the Agent image: it reaches the internet, every Service in the namespace, other Agents, the Kubernetes API and every node's kubelet and SSH, not `169.254.169.254`; unprivileged user namespaces work on the node checked.
- Decided (ADR): Browser ships with that reach documented. Containment is an Agent egress NetworkPolicy in `helm/agentbarn-api`, then the tenant release no longer giving Agent pods `allow-all-egress`; its own ticket and pull request, AF-565. Ticketed separately: removing `allow-all-egress`, which also narrows Firecrawl's egress and closes kube-state-metrics to all but Prometheus (AF-566); Redis without a password (AF-567); seccomp off on Agent pods (AF-569).
- Merged staging: the Browser migration now follows `e7b2d4f8a916`.

### 2026-12-14 — Re-review of PR #481 — branch `agent-browser-setting`

- Changed: a Chrome update downloads beside the installed Chrome and removes it only once the new one runs, so a failed update keeps a working browser; without room for two it still replaces it in place. New script tests: an install that exits 0 but leaves a Chrome that does not run is not recorded, and a failed update keeps the old Chrome. The running-Chrome test runs only on Linux, since the script reads `/proc`. The feature doc notes that Chrome's `/tmp` profile has no `ephemeral-storage` cap.
- Verified in k3d: Chrome unpacks to `browsers/chrome-<version>/chrome`; an older Chrome was updated beside it and removed in 9 seconds, and the Agent's browser opened example.com afterwards.
- Still open, for maintainers: the egress decision the ADR lists.

### 2026-12-14 — Review of PR #481 — branch `agent-browser-setting`

- Changed:
  - API: turning Browser on needs a storage size of at least 2Gi, refused (`409`) like the memory rule and naming the storage size to choose; while it is on, the Organization cannot choose a smaller one; a Platform Administrator's storage override can, and the Agent then starts without a browser. `AgentRead.browser_storage_too_small`. No migration.
  - Runtime: `browser-setup.sh` checks Chrome for Testing's Stable at each start and replaces an older Chrome; it records a finished install in `browser/chrome-installed` and removes any other Chrome directory, so an install cut short is redone instead of passing as installed.
  - Instructions: never pass `--no-sandbox` (490 characters). After staging added workflows, every section enabled came to 23,408, over the 23,000 budget, so the budget moved 500 characters from Template room: 23,500 and 16,500.
  - UI: the tile names the storage rule and says when storage is too small.
  - Docs: a Security section in [`../agent-browser.md`](../agent-browser.md); the ADR's new decisions and open points; storage sizes, `CONTEXT.md`, the RBAC brief, the index.
- Verified in k3d, in a throwaway pod shaped like an Agent's: Chrome's sandbox is on (`chrome://sandbox`: namespaces and seccomp-BPF; no `--no-sandbox`); `agent-browser install` installs a newer Chrome beside an older one and an interrupted extraction passes as installed, both measured before the script change; with it, a first run took 14 seconds, an unchanged rerun 0, an older Chrome was replaced in 10 seconds, and a running Chrome was left for the next start. Chrome's profile was in `/tmp`, not on the volume. Unit tests run the script against fake `npm`, `node`, `df` and `agent-browser`.
- Not done, for maintainers: egress containment, the sandbox on deployed clusters, hash-pinned downloads (see the ADR).

### 2026-12-09 — Agent Browser — branch `agent-browser-setting`

- Delivered: Owners and Admins turn Browser on or off on the Agent's Profile. Turning it on needs an OpenClaw Agent on a size with at least a 2Gi memory limit, and the refusal names the size to choose. A running Agent keeps going and shows "Pending: applies on restart"; at its next start it installs agent-browser 0.45.0 and Chrome for Testing in the background and gets a Browser section in `AGENTS.md`.
- Changed:
  - Image: `openclaw-base` carries the shared libraries and fonts Chrome loads, no browser; `VERSION` 0.7.10; the smoke test checks the libraries resolve.
  - Schema (migration `3d87eabae790`): `agent.browser_enabled`, `agent.running_browser`; the `agent.browser.manage` Permission row.
  - API: `PUT /organizations/{id}/agents/{agent_id}/browser`; `AgentRead.browser_enabled`, `pending_browser`, `browser_size_too_small`; the Organization's size choice under 2Gi is refused while Browser is on.
  - RBAC: `agent.browser.manage` for Organization Owners and Admins; no Agent Access Role grants it.
  - Events: `agent.browser.changed` (Organization scope, Security Audit).
  - Runtime: `browser-setup.sh` in the ConfigMap, run in the background by `start.sh`; restore points leave `browser/` out. The provisioning change moves the runtime configuration digest once, so running Agents are offered an update until they restart.
  - UI: the Browser tile in Runtime & deployment.
  - Docs: [`../agent-browser.md`](../agent-browser.md), the ADR, runtime and deployment, the RBAC brief, domain events, `CONTEXT.md`, the index.
- Verified: in the built image and in a throwaway k3d pod with a 2Gi limit, `browser-setup.sh` installs in 16 seconds, a second run skips, and `agent-browser open https://example.com` and `screenshot` work with CSS rendered; Chrome took about 226MiB anon (273MiB on a Wikipedia article).
- Verified at Agent level in local k3d, with this branch's API on a migrated copy of the dev database: the `409` refusals on Standard and on sizing down; a Medium Agent started on the new image with `browser-setup.sh` and the Browser section, installed in 18 seconds and put `agent-browser` on the gateway's `PATH`; asked through its model, the Agent ran `agent-browser skills get core` first, then opened example.com, saved a screenshot and closed the session. Turning it off showed pending until restart, and the next start shipped neither the script nor the section; on again, the next start reused the install. Both `agent.browser.changed` events projected to Security Audit records (run by hand, since the worker serves the shared stack).
- Follow-up: whether to add CJK fonts (the image has none).
