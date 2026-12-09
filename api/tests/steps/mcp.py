from uuid import UUID

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def there_is_a_personal_api_key(access_mode: str = "FULL"):
    def step(context):
        response = context.client.post(
            "/api/v1/auth/me/api-keys",
            json={"name": "MCP", "access_mode": access_mode},
            headers={"Authorization": f"Bearer {context.access_token}"},
        )
        context.api_key = response.json()["token"]
        context.api_key_id = response.json()["api_key"]["id"]

    return step


def mcp_request(
    context,
    method: str,
    params: dict | None = None,
    *,
    token: str | None = None,
    organization_id: UUID | None = None,
    headers: dict[str, str] | None = None,
):
    credential = context.api_key if token is None else token
    request_headers = {**MCP_HEADERS, **(headers or {})}
    if credential:
        request_headers["Authorization"] = f"Bearer {credential}"
    return context.client.post(
        f"/api/v1/organizations/{organization_id or context.organization.id}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers=request_headers,
    )


def call_tool(context, name: str, arguments: dict | None = None, *, token: str | None = None) -> dict:
    response = mcp_request(context, "tools/call", {"name": name, "arguments": arguments or {}}, token=token)
    return response.json()["result"]
