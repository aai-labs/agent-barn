# MCP endpoint

Each Organization has an MCP endpoint at `POST /api/v1/organizations/{organization_id}/mcp` that MCP-capable AI apps can connect to. It uses Streamable HTTP and authenticates with a Personal API Key sent as `Authorization: Bearer abk_...`. Session access JWTs are not accepted.

Claude Code example:

```text
claude mcp add --transport http agentbarn https://<host>/api/v1/organizations/<organization_id>/mcp --header "Authorization: Bearer abk_..."
```

Configure the key only in a tool you set up for yourself. A key entered in a Claude Team or Enterprise connector is shared by every member of that workspace, who all then act as you.

Tools follow the same Membership, Agent Access and Permission rules as the REST API. A read-only key sees and may call only read-only tools.
