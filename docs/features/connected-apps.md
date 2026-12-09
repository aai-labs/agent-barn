# Connected Apps

A Connected App is a person's OAuth grant letting one AI app act for them in one Organization through the [Agent Barn MCP Endpoint](inbound-mcp.md). Agent Barn is the authorization server ([decision](../adr/2026-12-09-agent-barn-acts-as-an-oauth-authorization-server.md)). Personal API Keys keep working beside it.

Delivery is in progress; [the epic change log](inbound-mcp/CHANGELOG.md) says which parts exist. This document describes what is built.

## OAuth clients

- An app is identified to Agent Barn as an OAuth client, stored in `oauth_client`. Only public clients are supported: no client secret, `token_endpoint_auth_method` `none`, the `authorization_code` grant (optionally with `refresh_token`) and `response_types` `code`.
- Redirect URIs must be `https`, `http` on a loopback host (`localhost`, `127.0.0.1`, `[::1]`), or a desktop app's own custom scheme such as `cursor://…` (RFC 8252). `javascript`, `data`, `file`, `vbscript`, `about` and `blob` are refused, as is `http` on any other host. A URI has no fragment and is at most 2,000 characters; a client lists 1 to 10.
- A custom scheme can be claimed by any app on the device, so a code sent there could reach another app. Authorization requires PKCE, which makes such a code useless to that app, and the consent page shows where the app sends you.
- **Registration** (RFC 7591): `POST /api/v1/oauth/register` with JSON client metadata. Anyone may register; no sign-in is needed. The body is capped at 16,000 bytes (`413`). Success is `201` with a generated `client_id`; unusable metadata is `400` with `error` `invalid_redirect_uri` or `invalid_client_metadata`. Both answers carry `Cache-Control: no-store`. The route is hidden from the OpenAPI schema.
- **Client ID Metadata Documents**: a `client_id` that is an `https` URL with a path names a JSON document the app publishes. `OAuthClientService.resolve` fetches it through the public-address pin in `../../api/infrastructure/public_http.py`, without following redirects, within 5 seconds and 5,000 bytes; the document's `client_id` must equal its URL. The result is stored and fetched again once it is a day old.

## Authorization and consent

- **Authorize**: the app sends the browser to `GET /api/v1/oauth/authorize` (hidden from the OpenAPI schema) with `response_type=code`, `client_id`, `redirect_uri`, `code_challenge` and `code_challenge_method=S256`, `resource`, and optionally `state` (up to 1,024 characters) and `scope`.
- The `redirect_uri` must be one the client registered, exactly, except that a loopback redirect may use any port (RFC 8252). An unknown client or unregistered redirect is shown to the person as a `400` page and never redirected.
- Every other problem goes back to the app's redirect URI as an OAuth error with its `state`: `unsupported_response_type`, `invalid_request` (PKCE missing or not `S256`, `state` too long), or `invalid_target`.
- `resource` must be exactly an existing Organization's Agent Barn MCP Endpoint, `{base}/api/v1/organizations/{organization_id}/mcp`. `{base}` is the `MCP_PUBLIC_BASE_URL` setting, or `WEB_APP_URL` when that is empty. The Organization in `resource` is the one the Connected App works in.
- Scopes: asking for `agents:read` without `agents:write` asks for read-only access; anything else, including no scope, asks for full access. Unknown scopes are ignored.
- A valid request is stored for 10 minutes and the browser goes to the web app's `/oauth/consent?request={id}`. A signed-out person logs in first and returns there.
- **Consent** uses session-only routes; a Personal API Key gets `403`. Only a member of the request's Organization may answer (`403` otherwise), and only while the request is open (`404` once expired or answered):
  - `GET /api/v1/oauth/authorization-requests/{id}`: the app's name, whether its `client_id` is a metadata URL, the redirect origin, whether all its redirects are loopback, the requested access and the Organization.
  - `POST …/{id}/approve` with `access_mode`: read-only, or full when the app asked for full (`422` otherwise). It returns `redirect_url`, the app's redirect URI with a single-use `code` valid for 5 minutes, `state` and `iss` (RFC 9207, `{base}/api/v1/oauth`).
  - `POST …/{id}/deny`: deletes the request and returns `redirect_url` with `error=access_denied`.
- The consent page shows "Agent Barn has not verified this app's name" unless the client is a metadata document, and warns when the app only receives answers on the person's own computer.
- Approval stages the Organization-scoped `connected_app.authorized` event for the Security Audit in the same transaction.

## Data

- `oauth_authorization`: one authorization request from the app's redirect to the code it exchanges, holding the PKCE challenge, the resource, the requested and granted access mode, the approving User and the code hash. Its `expires_at` is the request's lifetime until approval, then the code's.
- `connected_app`: the grant (User, Organization, client, access mode, security stamp, revocation and last use).
- `connected_app_token`: hashed access and refresh tokens with expiry, use and revocation times.

## Cleanup

The API chart's `oauth-purge` CronJob runs hourly (`../../api/domains/connected_apps/purge.py`). It deletes expired authorization requests and tokens, and clients older than seven days that no Connected App or pending request uses. It needs only the product database URL.

## Source map and change impact

- `../../api/domains/connected_apps/`: models, client metadata checks, redirect matching and fetcher (`clients.py`), repository, services, routes and purge.
- `../../ui/src/app/oauth/consent/page.tsx`, `../../ui/src/features/connected-apps/`: the consent page; `../../ui/tests/e2e/oauth-consent.spec.ts`.
- Changing the consent routes changes `../../api/developer_docs/operations-v1.json`.
- `../../api/migrations/versions/a7c3e9f41b28_add_connected_apps.py`: the four tables.
- `../../helm/agentbarn-api/templates/oauth-purge-cronjob.yaml`: the cleanup schedule.
