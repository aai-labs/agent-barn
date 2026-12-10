# Agent Barn MCP Endpoint — change log

Status: Completed
Epic: Agent Barn MCP Endpoint (10 slices)
Related context: [`../inbound-mcp.md`](../inbound-mcp.md), [`../public-api.md`](../public-api.md), [`../connected-apps.md`](../connected-apps.md), [`../../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md`](../../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md)

## Current state

- Delivered: per-Organization MCP endpoint authenticated with Personal API Keys; read-only tool filtering; `list_agents`; chat tools over Web Chat; read tools for Agent details, Tasks, conversations and tool calls; manage tools to start, stop, update, create and delete Agents; configuration tools; Workflow tools; OAuth client registration, metadata documents, authorization data and cleanup; authorize endpoint and consent page; return to the requesting page after login; token and revocation endpoints, OAuth discovery, and Connected App tokens at the MCP endpoint; Connected Apps listing and revocation on the account page; the "Connect an AI app" panel with each Organization's MCP URL, in Organization Settings → AI apps.
- In transition: none.
- Next: none in this epic. Still to check on staging, outside it: Claude.ai and Claude Code completing OAuth sign-in end to end, and whether `send_message`'s 25-second wait fits Claude's tool-call timeout and Traefik's response timeout.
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

### 2026-12-09 — slice 9

- Delivered: `POST /api/v1/oauth/token` (code with PKCE, rotating refresh tokens) and `POST /api/v1/oauth/revoke`; RFC 9728 and RFC 8414 metadata under `/.well-known/`; `resource_metadata` in MCP 401 challenges; `abo_` access tokens at the MCP endpoint as credential class `CONNECTED_APP`.
- Changed: `CurrentUserContext.api_key_access_mode` is now `access_mode`, also set for Connected Apps (wire fields unchanged); `get_api_key_user` replaced by the MCP route's `get_mcp_caller`; UI chart 0.6.1 → 0.7.0 routes the two discovery prefixes to the API; Next rewrites them in local development.
- Decided (in implementation): refresh tokens use the `abr_` prefix; a failed code exchange leaves the code unspent; revoking a refresh token revokes the Connected App.
- Follow-up: Connected Apps UI and connect panel (slice 10); confirm on staging that Claude completes the sign-in end to end.

### 2026-12-09 — slice 10

- Delivered: `GET /api/v1/auth/me/connected-apps` and `DELETE /api/v1/auth/me/connected-apps/{id}` with the `connected_app.revoked` audit event; `GET /api/v1/organizations/{organization_id}/mcp-endpoint`; account page Connected Apps section and "Connect an AI app" panel; Playwright spec.
- Decided (in implementation): only grants an app can still use are listed; the connect panel uses the selected Organization.
- Follow-up: the staging checks under Current state; the epic is complete.

### 2026-12-09 — slice 10 follow-up

- Changed: exchanging a code revokes the person's earlier Connected Apps for the same OAuth client in that Organization, so reconnecting an app replaces its grant. Decided by the maintainers.

### 2026-12-09 — staging merge (AF-500)

- Changed: the Connected Apps migration now follows staging's head `b6e1d4a8c372`; API chart 0.24.0 → 0.25.0, since staging's AF-500 also shipped as 0.24.0; `oauth-purge` runs at minute 47, because minute 23 would start four CronJobs; the chart check expects 15 CronJobs.

### 2026-12-09 — review fixes ([PR #479](https://github.com/aai-labs/agent-barn/pull/479))

- Changed, by review finding:
  - #1: every web app page sends `X-Frame-Options: DENY`; the consent and login pages also send `frame-ancestors 'none'`.
  - #2: `send_message` returns only the replies to the message it sent, and reads the turn again on every wakeup, so a reply that lands before the wait starts is not missed.
  - #3: a test proves a password change ends a live Connected App access token.
  - #4: the PR description gains a "How to review" section.
  - #5: per-process rate limits on OAuth registration (burst 20, then one per 10 seconds) and authorization (burst 30, then one per second), answered with `429` and `Retry-After`.
  - #6: a code exchange takes an advisory lock per person, Organization and app before revoking older grants, so two codes redeemed at once leave one live grant.
  - #7: `start_workflow_run` without `version_id` reuses the version of the run already started with that `client_request_id`.
  - #8: `update_agent` gains `reset_model` and `reset_max_turns`; `edit_configuration` gains `clear_description`.
  - #9: Google sign-in errors, `/signup` and onboarding keep the page to return to; onboarding keeps it in the tab through the Stripe return.
  - #10: a repeated `?next=` no longer breaks `/login`.
  - #11: a `grant_types` list holding non-strings is `400 invalid_client_metadata`, not `500`.
  - #12: every broken authorization request shows the error page; only the person's own answer goes back to the app.
  - #13: an unknown or purged client is told its registration expired and to connect again.
  - #14: `MCP_PUBLIC_BASE_URL` reaches the API through the chart value `mcpPublicBaseUrl` and Helmfile; the deploy workflows leave it empty.
  - #15: `httpx2` is a direct API dependency.
  - #16: `delete_agent` checks `confirm_name` again inside the lifecycle lock; `edit_configuration` refuses with `409` a draft another request started meanwhile.
  - #17: the read-only grant test asserts the refusal text.
  - #18: a read-only Connected App is refused with "This app was connected with read-only access".
- Follow-up: the "Connect an AI app" panel moves to Organization Settings.

### 2026-12-09 — review follow-up: AI apps in Organization Settings

- Changed: the "Connect an AI app" panel moved from the account page to a new Organization Settings section, AI apps (`?tab=ai-apps`), open to every Member. On the account page and Platform pages, which have no Organization in the address, it showed whichever Organization was visited last. Now it always shows the Organization in the address. The account page's Connected Apps section points there.

### 2026-12-09 — second review round ([PR #479](https://github.com/aai-labs/agent-barn/pull/479))

- Changed:
  - `edit_configuration` refuses with `409` a `draft_updated_at` sent after that draft was published or discarded, instead of applying the edit to a new draft.
  - Onboarding never returns to itself: a `next` pointing into onboarding gives way to its own `next`, in Google sign-in's landing and in the web app. Signing in again partway through no longer leaves it on "Finishing your setup".
  - The Connected Apps doc says refresh-token reuse is detected only until the cleanup job deletes the spent token once it expires, 30 days after it was issued.
- Follow-ups:
  - keep spent refresh tokens until their Connected App is revoked;
  - two simultaneous first sign-ins for a new metadata-URL client can collide on its `client_id` (`500` once per app);
  - `send_message` reads the chat signal cursor before its wait budget starts.

### 2026-12-09 — review follow-up: unverified accounts

- Changed: answering an app's connection request needs a verified email address, as creating a Personal API Key does. Before, someone unverified, such as an invitee who set a password through "Forgot password" instead of the invitation link, could approve and hand the app tokens that every MCP call then refused with `401`. Now the consent page says why and no tokens are issued.
- Follow-up: `send_message` can report `completed` while a reply's own delivery is still pending, because the turn's status comes only from the sent message's delivery.

### 2026-12-09 — staging follow-up: Claude.ai metadata document

- Changed: an app's metadata may list grant types Agent Barn doesn't support; they are left out instead of refusing the app. Claude.ai's metadata document lists `urn:ietf:params:oauth:grant-type:jwt-bearer` beside `authorization_code` and `refresh_token`, so on staging it was shown "This app's sign-in link is not valid". The token endpoint still refuses any grant type other than those two.

### 2026-12-10 — staging follow-up: ChatGPT metadata document

- Changed: an app that prefers another token endpoint auth method is accepted as a public client when it lists `none` in `token_endpoint_auth_methods_supported`. ChatGPT's metadata document prefers `private_key_jwt` but supports `none`, so ChatGPT on the web was shown "Only public clients (token_endpoint_auth_method none)". Agent Barn still issues no client secrets, and every sign-in still needs PKCE.
