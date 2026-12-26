# Agent Barn MCP Endpoint

The Agent Barn MCP Endpoint lets MCP-capable AI apps (Claude Code, Cursor, Codex, VS Code and others) work with one Organization's Agents through the Model Context Protocol. It is inbound: outside apps call Agent Barn. [Organization MCP Servers](mcp-servers.md) are the opposite direction.

## Contract

- One endpoint per Organization: `POST /api/v1/organizations/{organization_id}/mcp`. The Organization in the path is the Active Organization for every tool call. `GET` and other methods return 405.
- Streamable HTTP, stateless, JSON responses. Clients on protocol 2026-07-28 and clients that still send `initialize` are both served by the `mcp` SDK 2.x.
- A browser request whose `Origin` is not the web app's origin returns 403.
- The route is protocol-specific, hidden from the OpenAPI schema and not part of the v1 operation inventory.
- `GET /api/v1/organizations/{organization_id}/mcp-endpoint` returns the URL to Members; it is `{base}/api/v1/organizations/{organization_id}/mcp`, where `{base}` is `MCP_PUBLIC_BASE_URL` or `WEB_APP_URL`. Organization Settings → AI apps (`?tab=ai-apps`, open to every Member) shows it in the "Connect an AI app" panel for the Organization in the page's address, with OAuth-only steps for Claude.ai and Claude Desktop and Personal API Key steps only for tools a person sets up themselves. The account page has no Organization of its own, so it shows no MCP URL; its Connected Apps section points to AI apps instead.

## Authentication

- Bearer [Personal API Keys](public-api.md) (`abk_…`) or [Connected App](connected-apps.md) access tokens (`abo_…`) granted for the path Organization. Session access JWTs and any other bearer value return 401, as do unknown, revoked, expired or invalidated credentials. Every 401 carries `WWW-Authenticate: Bearer resource_metadata="…"`, pointing apps at the endpoint's [OAuth metadata](connected-apps.md#discovery) so they can sign the person in.
- The credential's User must be a current Member of the path Organization, otherwise 403. A Connected App's access mode limits tools the same way a key's does.
- Set up a key only in a personal tool each person configures for themselves, such as Claude Code, Cursor, Codex or VS Code. Do not put a Personal API Key in a Claude Team or Enterprise connector: there an Owner enters one credential for every member, so everyone acts as the key's User, shares their Web Chat threads and appears as them in audit.

## Authorization

Tools call the same domain services as the REST API, so Membership, Agent Access, concealment (404) and Permission (403) rules apply unchanged. Each tool is marked read-only or not. Read-only keys see only read-only tools in `tools/list` and get a `403` tool error if they call another one.

| Tool | Access mode | Permission |
| --- | --- | --- |
| `list_agents` | read-only | `agent.read` (visible Agents only) |
| `get_agent` | read-only | `agent.read` |
| `list_agent_tasks`, `get_agent_task` | read-only | `task.read` |
| `list_conversation_channels`, `get_conversation` | read-only | `activity.read` |
| `list_tool_calls` | read-only | `activity.read` |
| `list_templates` | read-only | `template.read` (Organization) |
| `start_agent`, `stop_agent` | write | `agent.lifecycle.manage` |
| `update_agent` | write | `agent.update` |
| `create_agent` | write | as `POST agents` |
| `delete_agent` | write, destructive | `agent.delete` |
| `get_agent_configuration` | read-only | `agent.read` |
| `edit_configuration`, `select_configuration` | write | `agent.update` |
| `list_workflows`, `get_workflow` | read-only | `organization.read` |
| `list_workflow_runs`, `get_workflow_run` | read-only | `agent.read` on the run's Agent |
| `start_workflow_run` | write | `agent.update` on the chosen Agent |
| `send_message` | write | `agent.update`, then `activity.read` to wait for the reply |
| `get_messages` | read-only | `activity.read` |
| `list_chats` | read-only | `activity.read` |
| `stop_generation` | write | `agent.update` |

## Read tools

- Each read tool returns what its REST route returns for the same Agent: `GET agents/{agent_id}`, the Agent's Tasks routes, the Conversations channel and channel-messages routes, and `GET agents/{agent_id}/tool-calls`. MCP pages are capped at 100 items.
- `get_conversation` does not refuse the Web Chat Connection, like its REST route ([Web Chat](web-chat.md#conversations-are-per-member)).

## Manage tools

- `update_agent` changes only the name, model, command approval mode, verbose mode and turn limit, and only the fields passed. `reset_model` and `reset_max_turns` return the model to the Organization's default and the turn limit to the platform default; passing a value together with its reset flag is `422`. A running Agent refuses it with `409` unless `restart` is true, as for `PATCH agents/{agent_id}`.
- `create_agent` takes a template, model and the same settings, never credentials, secrets or skills. It provisions the Agent's artifact bucket in the same call, where the REST route runs that as a background task.
- `delete_agent` requires `confirm_name` to equal the Agent's exact name, else `422`. This check is the endpoint's own rule: `manage_tools.py` checks it before the deletion starts, and `AgentService.delete_agent` checks it again inside the Agent's lifecycle lock, so an Agent renamed meanwhile is not deleted.
- `list_templates` returns each template's key, name, source, latest version and description, without its Markdown.

## Configuration tools

- `edit_configuration` edits the Agent's Override Draft ([Agent configuration overrides](agents.md#tuning-and-configuration-overrides)): template name, description and the eight Markdown files, only those passed. `clear_description` removes the description; passing it with `description` is `422`. It starts the draft from the active configuration when there is none. Once a draft exists it needs the draft's `updated_at` as `draft_updated_at`, else `409`; a stale value is `409` too, including one sent after that draft was published or discarded. A draft another request started after this one looked is not edited: that is `409` as well.
- With `publish`, the edited draft becomes a new override version and the draft is gone. Starting, editing and publishing commit one after another, as the separate draft routes do, so a failed publish leaves the edited draft.
- Publishing never changes what the Agent runs. `select_configuration` pins a version on a stopped Agent (`409` while running) with the Agent's `updated_at` as `expected_agent_updated_at`, and it applies at the next start. Skill requirements and runtime settings are not part of these tools.

## Workflow tools

- The tools call the same services as the Organization [Workflow](agent-workflows.md) and Workflow run routes, so a run started over MCP is an ordinary run: it shows in the UI and follows the same admission, usage and approval rules.
- `start_workflow_run` requires `client_request_id`; retrying with the same value returns the same run. `version_id` defaults to the version of the run already started with that `client_request_id`, else the Workflow's latest saved version, so a retry still returns its run after a newer version is saved.
- Editing, archiving, cancelling, re-running and deciding approvals are not MCP tools.

## Chat

- Chats are the caller's own [Web Chat](web-chat.md) threads: a chat started over MCP shows in the Agent's Chat tab and the other way round. `chat_id` is the Web Chat `thread_id`; `get_messages` defaults to `main`.
- `send_message` without `chat_id` starts a new chat with a server-generated UUID. It is refused with a `409` tool error when the Agent is not `RUNNING`; Web Chat's own Tier and usage checks apply as for `POST messages`.
- `send_message` then waits up to `wait_seconds` (0–25, default 25) and returns the sent message, the Agent's replies to that message so far (replies the runtime sent for that message's delivery, never a late reply to an earlier message) and a `status`: `completed`, `failed` or `cancelled` once the turn ends; `awaiting_approval` when a reply asks for a command approval, answered by another `send_message` with that `approval_id`; `pending` when the wait ran out, after which `get_messages` with `after_message_id` reads the rest.
- Refusing a stopped Agent is the endpoint's own rule, in `chat_tools.py`; Web Chat itself accepts messages for a stopped Agent.

## Source map and change impact

- `../../web/src/features/connected-apps/components/connect-ai-app-panel.tsx`: the connect panel.
- `../../api/domains/inbound_mcp/routes.py`: the URL route, and the thin MCP route wired to the `require_web_app_origin` and `get_mcp_caller` dependencies. `get_mcp_caller` accepts Personal API Keys and Connected App tokens, adds the `resource_metadata` challenge to 401s, and leaves write checks to the caller.
- `../../api/domains/inbound_mcp/host.py`: per-request stateless session manager (`mcp_exchange`), tool host (`mcp_tool`, `current_context`, `service`), read-only filtering and guard, HTTP error to tool error mapping.
- `../../api/domains/inbound_mcp/*_tools.py`: tools by capability; each calls an existing service.
- `AgentService.edit_agent_override` in `../../api/domains/agents/service.py`: starts, edits and optionally publishes the Override Draft for `edit_configuration`.
- `WebChatService.await_reply` in `../../api/domains/web_chat/service.py`: reads the sent message's turn (the message and the replies whose delivery names its delivery as their source) when it starts and again on every Communication signal, until the turn settles, an approval is asked for or the wait ends. A turn that ended before the wait began is returned at once.
- The domain has no models, repository or service of its own: it owns no persistence or workflow and adapts existing services to MCP.
- `require_write_access` in `../../api/domains/auth/utils.py` is the single read-only rule for REST and MCP.
- Decision record: [`../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md`](../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md). Delivery state: [`inbound-mcp/CHANGELOG.md`](inbound-mcp/CHANGELOG.md).
