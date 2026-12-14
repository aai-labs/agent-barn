# Agent Barn acts as an OAuth authorization server

Status: Accepted
Date: 2026-12-09

AI apps connecting to the [Agent Barn MCP Endpoint](../features/inbound-mcp.md) can sign a person in with OAuth 2.1 instead of a pasted Personal API Key, so Agent Barn runs its own authorization server and issues tokens for Connected Apps. The maintainers chose this for better user experience and security than pasted keys: each person connects as themselves, including in a shared Claude Team or Enterprise connector.

Decided with it (maintainers, 2026-12-09): the grant is called a Connected App; the scopes `agents:read` and `agents:write` match the read-only and full API key access modes, and the person may grant read-only on the consent page whatever the app asked for; access tokens last one hour and refresh tokens 30 days, renewed on each use; reusing a refresh token that was already exchanged revokes the whole Connected App.
