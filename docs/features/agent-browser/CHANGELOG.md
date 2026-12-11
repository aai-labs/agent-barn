# Agent Browser — change log

Status: Active
Epic: Agent Browser (requested 2026-12-09; no ticket yet)
Related context: [Agent Browser](../agent-browser.md), [Agent Sizes](../agent-sizes.md), [runtime and deployment](../../architecture/runtime-and-deployment.md), [ADR (proposed)](../../adr/2026-12-09-agents-install-their-own-browser.md), [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md)

An Organization turns Browser on for an Agent; at its next start the Agent gets agent-browser and Chrome for Testing on its volume and is told how to use them. The first user is a developer Agent that checks features in our own dashboard.

## Current state

- Delivered (on branch `agent-browser-setting`, not merged): the Chrome libraries in `openclaw-base` 0.7.10; the per-Agent setting with `agent.browser.manage`, the 2Gi memory rule, `pending_browser` and its audit Event; the background install and the `AGENTS.md` section at start; the Browser tile.
- In transition: nothing. Agents without Browser on start exactly as before, apart from the new image's libraries.
- Next: merge; then turn it on for a test Agent on a deployed stack and check `agent-browser open` and a screenshot from the Agent itself before turning it on for the developer Agent.
- Blockers: the ADR is Proposed until maintainers confirm the points it lists. Open, none blocking: whether the default 1Gi storage size should also be refused (the install needs about 440MB and skips itself under 700MiB free); whether Hermes follows.

## Changes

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
