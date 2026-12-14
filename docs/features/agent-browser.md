# Agent Browser

## Read when

Read before changing an Agent's Browser setting, who may turn it on, the memory it needs, what a start with it installs or tells the Agent, the libraries in `openclaw-base`, or `pending_browser`.

## Role in the system

An Organization's Owners and Admins turn **Browser** on for an Agent. At its next start an OpenClaw Agent on a size with enough memory installs [agent-browser](https://github.com/vercel-labs/agent-browser) and Chrome for Testing onto its volume and is told how to use them, so it can drive a real browser: log in, click through a web app, take screenshots. Reading and searching the web still go through Firecrawl. The first user is a developer Agent that checks features in our own dashboard. Delivered as [its epic](agent-browser/CHANGELOG.md); why the image carries a browser's libraries but no browser is in [its ADR](../adr/2026-12-09-agents-install-their-own-browser.md).

**It is not a permission.** Every OpenClaw image carries the libraries Chrome needs, so any Agent can download a browser by itself. The setting decides the memory check, the install at start and the instructions; it does not stop an Agent with Browser off from installing one.

## Invariants

- **Stored on the Agent.** `agent.browser_enabled`, false by default, never set on hire. A Bot has none of its own (`409` on a Bot, as for the size): it shares its parent's pod, so it can run the browser the parent installed, but its own `AGENTS.md` does not mention it.
- **Who.** `agent.browser.manage`, an Organization role permission held by Owners and Admins. No Agent Access Role grants it, so an Agent's own Owner or Editor who is a Member cannot, as with [Agent Sizes](agent-sizes.md#organization-choice): a browser needs a bigger size and several hundred MB of the Agent's volume. The route resolves the Agent through `AgentAuthorization.require_action` first (`404` when concealed, `403` when visible without the grant), then checks the Organization grant; `allowed_actions` lists it for Owners and Admins. No Platform Administrator switch gates it per Organization; the memory rule below is the practical gate. Whoever may restart the Agent applies a pending change by doing so.
- **OpenClaw only.** Turning it on for a Hermes Agent is refused (`400`). Turning it off is always accepted.
- **At least a 2Gi memory limit.** `BROWSER_MIN_MEMORY_LIMIT_BYTES` (`../../api/domains/agents/browser.py`). Turning it on for an Agent whose size has less is refused (`409`); the message names the smallest size the Organization can choose that has enough, says to ask a platform administrator when none can be chosen, and says a platform administrator set the size when one did. While it is on, the Organization's own size choice under 2Gi is refused (`409`, "Turn Browser off first"). Both are checked again under the Agent's row lock and a share lock on the size row, so neither can slip past the other.
- **What the platform can still do.** A Platform Administrator's [override](agent-sizes.md#platform-override), a catalog edit or a new default can put an Agent with Browser on under 2Gi; none is refused. The Agent then starts without a browser rather than into an OOM kill, and `AgentRead.browser_size_too_small` says so.
- **Read at every start; never touches a running pod.** A start gives the pod a browser when it is on, the Agent is OpenClaw, and the size it starts on has at least 2Gi (`browser_applies`). `agent.running_browser` records whether it did, `null` when not running, beside `running_resources`; stop clears it. `AgentRead.pending_browser` is true while a running pod started otherwise than a start now would. The write takes the Agent's lifecycle lock (`409` while one is held), since a start or stop can save the whole row, and writes only `browser_enabled` on the locked row.
- **Audited.** `agent.browser.changed`, Organization scope, Security Audit, with the setting before and after; an unchanged save records nothing. See [domain events](domain-events.md).

## What a start with it does

- **The image.** `openclaw-base` carries the shared libraries and fonts Chrome loads (`libglib2.0-0`, `libnss3`, `libgbm1`, `fonts-liberation`, `fonts-noto-color-emoji` and the rest in the Dockerfile), 52MB measured on `node:22-bookworm-slim`, for every Agent. Chrome itself is not in the image. Without the libraries Chrome fails with `libglib-2.0.so.0: cannot open shared object file`; Lightpanda runs without them but renders no CSS. One image per runtime remains, so managed updates, `pinned_runtime_image` rollback and the runtime configuration digest are unchanged.
- **The install.** The ConfigMap gets `browser-setup.sh`, which `start.sh` runs in the background before the gateway starts, so a first start's download never holds the gateway back and a failure never stops the start. It installs `agent-browser` at the pinned version (`AGENT_BROWSER_VERSION`, 0.45.0) with an npm prefix on the volume, runs `agent-browser install` for Chrome for Testing, links `~/.agent-browser` (Chrome and agent-browser's own state) to the volume, and puts `agent-browser` on `PATH` through `/home/node/.local/bin`. Everything lives under `/home/node/.openclaw/browser` (about 440MB: 23MB of npm package, 414MB of Chrome), so only the first start downloads; a later one only relinks. It skips the download, and logs why, when the volume has under 700MiB free; the default [storage size](agent-storage-sizes.md) is 1Gi, so an Agent with much on its volume may need a bigger one. Its log is `/home/node/.openclaw/browser/install.log`.
- **The instructions.** `AGENTS.md` gets a short Browser section (`BROWSER_INSTRUCTIONS`): run `agent-browser skills get core` before first use, use it for logins, web apps and screenshots, keep using web tools to read and search, where the log is, install other browser tools such as Playwright under `/home/node/.openclaw/browser` because only the volume survives a restart, and `agent-browser close` when done. It counts against the [platform sections' budget](../architecture/runtime-and-deployment.md).
- **Restore points** leave `browser/` out: it is reinstalled at the next start. A browser profile or saved login under it is therefore not restored.
- **Turning it off** stops the install and the instructions at the next start but leaves what is on the volume (about 440MB). `agent-browser` is then no longer on `PATH`, since `/home/node/.local/bin` is not on the volume, but the Agent can still run it by its full path. Turning it on again reuses the install.

## Memory

Measured in a pod, a gateway idles near 240MiB and Chrome with two real pages took 573MiB, which a 1Gi limit cannot hold alongside V8's heap; hence the 2Gi rule. In a throwaway pod in the local k3d cluster on 2026-12-09 (the built image, 2Gi limit, no gateway running), Chrome took about 226MiB of anonymous memory with example.com open and 273MiB with a Wikipedia article; the install took 16 seconds. In an Agent started through the API on the same day (Medium size, 2Gi, gateway running), the pod's anonymous memory was 296MiB idle, 523MiB with example.com open, 621MiB with a Wikipedia article and 368MiB after `agent-browser close`; the install took 18 seconds and the next start reused it. The image has no CJK fonts, so those scripts render as boxes in screenshots. Watch `anon` in `/sys/fs/cgroup/memory.stat`, or the Agent's Resource usage tab.

## API

| Route | Does |
| --- | --- |
| `PUT /api/v1/organizations/{id}/agents/{agent_id}/browser` | `{enabled}`; answers with `AgentRead`. Accepted while the Agent runs |

`AgentRead` carries `browser_enabled`, `pending_browser`, `browser_size_too_small`, and `agent.browser.manage` in `allowed_actions` for Owners and Admins.

## UI

Agent configuration → Profile → Runtime & deployment: the **Browser** tile, with a switch for Owners and Admins of an OpenClaw Agent, saved at once. A refusal (too little memory) shows the API's message. "Pending: applies on restart" shows while `pending_browser` is true, with **Restart to apply** for whoever holds `agent.lifecycle.manage`. An Agent with Browser on and too little memory says it starts without one; a Hermes Agent's tile says "OpenClaw agents only". Bots show no tile.

## Source map

| Concern | Source |
| --- | --- |
| The rule (who gets one at start, the 2Gi limit, pending), the request DTO | `../../api/domains/agents/browser.py` |
| Turning it on or off, the refusals, `AgentRead` fields, start and stop | `set_agent_browser`, `_browser_fields`, `_assemble_agent`, `_record_started` and `record_stop` in `../../api/domains/agents/service.py` |
| The write under the row lock, the size re-check, the Event | `set_agent_browser_with_event` and `set_agent_size_with_event` in `../../api/domains/agents/repository.py` |
| Route | `../../api/domains/agents/routes.py` |
| Instructions and pinned version | `../../api/domains/agents/builders/browser.py`; `build_config_map` in `../../api/domains/agents/builders/openclaw.py` |
| Install | `../../api/domains/agents/scripts/openclaw/browser-setup.sh`, run by `start.sh` |
| Libraries | `../../openclaw-base/Dockerfile`, checked by `../../openclaw-base/smoke-test.sh` |
| Restore point exclusion | `OPENCLAW_EXCLUDED` in `../../api/domains/agents/restore_point_job.py` |
| Permission | `AGENT_BROWSER_MANAGE` in `../../api/domains/rbac/catalog.py`; `allowed_actions` in `../../api/domains/agents/authorization.py` |
| Migration | `../../api/migrations/versions/3d87eabae790_let_organizations_turn_on_an_agents_browser.py` |
| UI | `../../ui/src/features/agents/components/agent-browser-tile.tsx`, `../../ui/src/features/agents/hooks/use-set-agent-browser.ts` |
| Tests | `../../api/tests/integration/test_agent_browser.py`, `../../api/tests/integration/test_agent_browser_migration.py`, `../../api/tests/unit/test_agent_browser.py`, `../../api/tests/unit/test_agents_md_budget.py`, `../../ui/tests/e2e/agent-browser.spec.ts` |

## Change impact

Moving the 2Gi limit changes which Agents may turn it on and which start with a browser, at their next start. Bumping `AGENT_BROWSER_VERSION` reinstalls agent-browser at every Agent's next start (Chrome is kept); check that `agent-browser skills get core` and `agent-browser install` still exist. A library removed from the Dockerfile breaks Chrome for every Agent with Browser on; the smoke test lists them. Adding Hermes needs the libraries in `hermes-base`, its start script and its instructions. The Browser section (463 characters) counts against the `AGENTS.md` budget; with it, every section enabled comes to about 22,900 of 23,000.
