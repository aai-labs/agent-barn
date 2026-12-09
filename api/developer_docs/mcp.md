# MCP endpoint

Each Organization has an MCP endpoint at `POST /api/v1/organizations/{organization_id}/mcp` (the account page's "Connect an AI app" panel and `GET /api/v1/organizations/{organization_id}/mcp-endpoint` give its exact URL) that MCP-capable AI apps can connect to. It uses Streamable HTTP. Apps that support MCP OAuth sign you in through Agent Barn: add the URL with no credential, and the app opens Agent Barn in your browser to log in and approve it with full or read-only access. Other tools can send a Personal API Key as `Authorization: Bearer abk_...`. Session access JWTs are not accepted.

Claude Code example:

```text
claude mcp add --transport http agentbarn https://<host>/api/v1/organizations/<organization_id>/mcp --header "Authorization: Bearer abk_..."
```

Configure the key only in a tool you set up for yourself. A key entered in a Claude Team or Enterprise connector is shared by every member of that workspace, who all then act as you. Add such connectors without a key, so each member signs in as themselves.

Tools follow the same Membership, Agent Access and Permission rules as the REST API. A read-only key sees and may call only read-only tools.

Tools:

- `list_agents`: the Agents you can see.
- `get_agent`: one Agent's details.
- `list_agent_tasks`, `get_agent_task`: an Agent's Tasks.
- `list_conversation_channels`, `get_conversation`: the Agent's conversations on its connected platforms.
- `list_tool_calls`: the tools the Agent called.
- `list_templates`, `create_agent`: create a stopped Agent from a template.
- `start_agent`, `stop_agent`, `update_agent`: run and change an Agent.
- `delete_agent`: delete an Agent; `confirm_name` must be its exact name.
- `get_agent_configuration`, `edit_configuration`, `select_configuration`: edit an Agent's configuration files, publish them as a version and switch a stopped Agent to it. The new version applies when the Agent next starts.
- `list_workflows`, `get_workflow`, `start_workflow_run`, `list_workflow_runs`, `get_workflow_run`: run a Workflow on an Agent and follow the run. Generate a new `client_request_id` for each run and reuse it when retrying.
- `send_message`: send a message to a running Agent and wait up to `wait_seconds` (max 25) for its reply. Omit `chat_id` to start a new chat; pass the returned `chat_id` to continue it. A `pending` status means the Agent is still working; read the reply later with `get_messages`.
- `get_messages`, `list_chats`: read your chats with an Agent. They are the same chats as the Agent's Chat tab.
- `stop_generation`: stop the Agent's current reply in a chat.
