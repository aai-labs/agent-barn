# Agent Barn MCP Endpoint — change log

Status: Active
Epic: Agent Barn MCP Endpoint (10 slices)
Related context: [`../inbound-mcp.md`](../inbound-mcp.md), [`../public-api.md`](../public-api.md), [`../../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md`](../../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md)

## Current state

- Delivered: per-Organization MCP endpoint authenticated with Personal API Keys; read-only tool filtering; `list_agents`.
- In transition: none.
- Next: chat tools over Web Chat (slice 2).
- Blockers: none.

## Changes

### 2026-12-09 — slice 1

- Delivered: `POST /api/v1/organizations/{organization_id}/mcp` serving protocol 2026-07-28 and legacy `initialize` clients; Personal API Key authentication; Origin check; `list_agents`.
- Changed: new `mcp` 2.x API dependency; new `get_api_key_user` auth dependency; `require_write_access` replaces the inline read-only checks in `get_current_user` and `require_platform_admin`.
- Follow-up: chat tools (slice 2).
