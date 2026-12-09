# Agent Barn MCP Endpoint

The Agent Barn MCP Endpoint lets MCP-capable AI apps (Claude Code, Cursor, Codex, VS Code and others) work with one Organization's Agents through the Model Context Protocol. It is inbound: outside apps call Agent Barn. [Organization MCP Servers](mcp-servers.md) are the opposite direction.

## Contract

- One endpoint per Organization: `POST /api/v1/organizations/{organization_id}/mcp`. The Organization in the path is the Active Organization for every tool call. `GET` and other methods return 405.
- Streamable HTTP, stateless, JSON responses. Clients on protocol 2026-07-28 and clients that still send `initialize` are both served by the `mcp` SDK 2.x.
- A browser request whose `Origin` is not the web app's origin returns 403.
- The route is protocol-specific, hidden from the OpenAPI schema and not part of the v1 operation inventory.

## Authentication

- Bearer [Personal API Keys](public-api.md) (`abk_…`) only. Session access JWTs and any other bearer value return 401 with `WWW-Authenticate: Bearer`, as do unknown, revoked, expired or invalidated keys.
- The key's User must be a current Member of the path Organization, otherwise 403.
- Set up a key only in a personal tool each person configures for themselves, such as Claude Code, Cursor, Codex or VS Code. Do not put a Personal API Key in a Claude Team or Enterprise connector: there an Owner enters one credential for every member, so everyone acts as the key's User, shares their Web Chat threads and appears as them in audit.

## Authorization

Tools call the same domain services as the REST API, so Membership, Agent Access, concealment (404) and Permission (403) rules apply unchanged. Each tool is marked read-only or not. Read-only keys see only read-only tools in `tools/list` and get a `403` tool error if they call another one.

| Tool | Access mode | Permission |
| --- | --- | --- |
| `list_agents` | read-only | `agent.read` (visible Agents only) |

## Source map and change impact

- `../../api/domains/inbound_mcp/routes.py`: thin route wired to the `require_web_app_origin` and `get_api_key_user` dependencies.
- `get_api_key_user` in `../../api/domains/auth/utils.py`: authenticates Personal API Keys only and leaves write checks to the caller.
- `../../api/domains/inbound_mcp/host.py`: per-request stateless session manager (`mcp_exchange`), tool host (`mcp_tool`, `current_context`, `service`), read-only filtering and guard, HTTP error to tool error mapping.
- `../../api/domains/inbound_mcp/*_tools.py`: tools by capability; each calls an existing service.
- The domain has no models, repository or service of its own: it owns no persistence or workflow and adapts existing services to MCP.
- `require_write_access` in `../../api/domains/auth/utils.py` is the single read-only rule for REST and MCP.
- Decision record: [`../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md`](../adr/2026-12-09-agent-barn-exposes-an-mcp-endpoint.md). Delivery state: [`inbound-mcp/CHANGELOG.md`](inbound-mcp/CHANGELOG.md).
