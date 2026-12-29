# Agent egress proxy — change log

Status: Active
Epic: MDP-149
Related context: [ADR: egress proxy](../../adr/2026-12-29-organizations-can-send-agent-traffic-through-an-egress-proxy.md), [ADR: credential gateway](../../adr/2026-09-02-credential-gateway-egress-modes.md), [`../integrations.md`](../integrations.md#optional-credential-isolation), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../rbac/IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md)

## Current state

- Delivered: the decision only. No proxy exists yet, and Agents reach the internet as before.
- In transition: none.
- Next: AF-611, Watch mode. An Organization can turn on recording of where its Agents connect.
- Later, in this order unless a blocker moves one: a preview of what Enforce would block, with one-click approval; package downloads and GitHub credentials; Enforce; the remaining providers and the Agent Browser.
- Blockers for Watch: none. If the AF-565 NetworkPolicy ([aai-labs/agent-barn#541](https://github.com/aai-labs/agent-barn/pull/541)) merges first, Watch must add the proxy to it; otherwise AF-565 must.
- Blockers for Enforce: AF-565 merged and deployed, the tenant release no longer giving Agent pods `allow-all-egress`, and confirmation that staging and the public cluster enforce NetworkPolicies.
- To check before Teams is used with the proxy: real Teams messages on staging. The local trial did not cover them.

## Changes

### 2026-12-29 — AF-611 — The decision

- Added: the ADR and this log. No behaviour changed.
