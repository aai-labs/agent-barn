# Agent Barn MCP Endpoint — change log

Status: Active
Epic: Agent Barn MCP Endpoint (10 slices)
Related context: [`../inbound-mcp.md`](../inbound-mcp.md), [`../public-api.md`](../public-api.md), [`../connected-apps.md`](../connected-apps.md), [`../../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md`](../../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md)

## Current state

- Delivered: per-Organization MCP endpoint authenticated with Personal API Keys; read-only tool filtering; `list_agents`; chat tools over Web Chat; read tools for Agent details, Tasks, conversations and tool calls; manage tools to start, stop, update, create and delete Agents; configuration tools; Workflow tools; OAuth client registration, metadata documents, authorization data and cleanup; authorize endpoint and consent page; return to the requesting page after login.
- In transition: OAuth sign-in for Connected Apps; a person can approve an app, but nothing exchanges the code for tokens yet.
- Next: token endpoint, discovery and OAuth tokens at the MCP endpoint (slice 9).
- Blockers: none.

## Changes

### 2026-12-09 — slice 1

- Delivered: `POST /api/v1/organizations/{organization_id}/mcp` serving protocol 2026-07-28 and legacy `initialize` clients; Personal API Key authentication; Origin check; `list_agents`.
- Changed: new `mcp` 2.x API dependency; new `get_api_key_user` auth dependency; `require_write_access` replaces the inline read-only checks in `get_current_user` and `require_platform_admin`.
- Follow-up: chat tools (slice 2).

### 2026-12-09 — slice 2

- Delivered: `send_message`, `get_messages`, `list_chats`, `stop_generation` over the caller's Web Chat threads; `send_message` refuses a non-running Agent and waits up to 25 seconds for the reply.
- Changed: the Web Chat message stream is split into an update loop and its SSE framing; new `WebChatService.await_reply` and `WebChatTurnRead`. The Web Chat stream's behaviour is unchanged.
- Follow-up: read tools (slice 3). The 25-second wait against Claude's tool-call timeout and Traefik's response timeout is still to be checked on staging.

### 2026-12-09 — slice 3

- Delivered: `get_agent`, `list_agent_tasks`, `get_agent_task`, `list_conversation_channels`, `get_conversation`, `list_tool_calls`, each calling the service behind its REST route.
- Changed: none outside `inbound_mcp`.
- Follow-up: manage tools (slice 4).

### 2026-12-09 — slice 4

- Delivered: `start_agent`, `stop_agent`, `update_agent`, `list_templates`, `create_agent`, `delete_agent`; delete requires the Agent's exact name.
- Changed: none outside `inbound_mcp`.
- Follow-up: configuration tools (slice 5).

### 2026-12-09 — slice 5

- Delivered: `get_agent_configuration`, `edit_configuration` (draft edit with optional publish), `select_configuration`.
- Changed: new `AgentService.edit_agent_override` with `AgentOverrideEdit` and `AgentOverrideEditRead`, chaining the existing draft start, update and publish steps. The REST configuration routes are unchanged.
- Follow-up: Workflow tools (slice 6).

### 2026-12-09 — slice 6

- Delivered: `list_workflows`, `get_workflow`, `start_workflow_run` (required `client_request_id`, latest version by default), `list_workflow_runs`, `get_workflow_run`. This completes the Personal API Key tool set.
- Changed: none outside `inbound_mcp`.
- Follow-up: OAuth slices 7–10.

### 2026-12-09 — slice 7

- Delivered: `connected_apps` domain and migration (`oauth_client`, `oauth_authorization`, `connected_app`, `connected_app_token`); `POST /api/v1/oauth/register` for public clients; Client ID Metadata Document resolution; hourly `oauth-purge` CronJob; ADR and glossary term **Connected App**.
- Decided: scopes `agents:read`/`agents:write` with the person choosing on consent; one-hour access and 30-day rolling refresh tokens; refresh token reuse revokes the Connected App.
- Changed: API chart 0.23.0 → 0.24.0; test cleanup truncates `oauth_client`.
- Follow-up: authorize endpoint and consent page (slice 8).

### 2026-12-09 — slice 7 follow-up

- Changed: OAuth client redirect URIs also accept desktop apps' custom schemes (RFC 8252), refusing `javascript`, `data`, `file`, `vbscript`, `about` and `blob`. Decided by the maintainers so Cursor versions that register `cursor://` can connect.

### 2026-12-09 — slice 8

- Delivered: `GET /api/v1/oauth/authorize` (PKCE S256, exact redirect match with any loopback port, `resource` = an Organization's MCP URL, RFC 9207 `iss`); session-only consent routes `GET/approve/deny /api/v1/oauth/authorization-requests/{id}`; consent page `/oauth/consent`; `connected_app.authorized` audit event; login returns to `?next=` for password and Google sign-in.
- Decided (in implementation): a request without `agents:read`-only scope asks for full access; requests last 10 minutes and codes 5 minutes; `MCP_PUBLIC_BASE_URL` (default `WEB_APP_URL`) builds the MCP and issuer URLs.
- Fixed: malformed redirect URIs and `http://[::1]` without a port were mishandled at registration.
- Follow-up: token endpoint, discovery and `abo_` tokens (slice 9).
