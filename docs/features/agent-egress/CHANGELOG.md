# Agent egress proxy — change log

Status: Active
Epic: MDP-149
Related context: [`../agent-egress.md`](../agent-egress.md), [ADR: egress proxy](../../adr/2026-12-29-organizations-can-send-agent-traffic-through-an-egress-proxy.md), [ADR: credential gateway](../../adr/2026-09-02-credential-gateway-egress-modes.md), [`../integrations.md`](../integrations.md#optional-credential-isolation), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../rbac/IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md)

## Current state

- Delivered: Watch mode (AF-611). An Organization can turn on recording of where its Agents connect. It is off by default. [Agent egress proxy](../agent-egress.md) describes how it behaves.
- In transition: none.
- Next: a preview of what Enforce would block, with one-click approval, and the job that deletes history after 90 days ([AF-613](https://aai-labs.atlassian.net/browse/AF-613)).
- Later, in this order unless a blocker moves one: package downloads and GitHub credentials; Enforce; the remaining providers and the Agent Browser.
- If the AF-565 NetworkPolicy ([aai-labs/agent-barn#541](https://github.com/aai-labs/agent-barn/pull/541)) merges before Watch, Watch must add the proxy to it; otherwise AF-565 must.
- Blockers for Enforce: AF-565 merged and deployed, the tenant release no longer giving Agent pods `allow-all-egress`, and confirmation that staging and the public cluster enforce NetworkPolicies.
- To check before Teams is used with the proxy: real Teams messages on staging. The local trial did not cover them.

## Changes

### 2026-12-30 — AF-611 — Watch mode

- Added: the `agentbarn-api-egress` Deployment, its alert, and the `egress-proxy` Compose service; the tables for modes, proxy tokens and destinations; the Permissions `egress.read` and `egress.manage`; the audited Event `organization.network_access.changed`; the routes under `/organizations/{organization_id}/network-access`; and Settings → Network access.
- Changed: with Watch on, an Agent's pod gets proxy settings and a token at its next start, and the credential gateway records the hosts it contacts for that Agent. With it off, the pod gets neither. The Hermes and OpenClaw base images carry patches that apply only when the pod has proxy settings.
- Checked on local k3d with one Agent on each runtime and a Bot: Slack on both runtimes, and Discord and Telegram on OpenClaw, connected through the proxy; sites the Agents opened and a Custom API request were listed; private addresses were refused; Slack, Discord and WhatsApp reconnected after the proxy restarted; and turning Watch off restored the pods.
- Not checked live: Teams, WhatsApp messages, files sent in chats, and MCP server or Gmail requests through the gateway.
- Changed after review: Settings shows when a destination was first seen and can restart every Agent that needs it; name lookups are limited per Agent and to 10 seconds; the chart always deploys the proxy.
- Follow-up: old destinations are not deleted yet; [AF-613](https://aai-labs.atlassian.net/browse/AF-613) adds that.

### 2026-12-29 — AF-611 — The decision

- Added: the ADR and this log. No behaviour changed.
