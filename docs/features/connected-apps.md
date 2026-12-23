# Connected Apps

A Connected App is a person's OAuth grant letting one AI app act for them in one Organization through the [Agent Barn MCP Endpoint](inbound-mcp.md). Agent Barn is the authorization server ([decision](../adr/2026-12-09-agent-barn-acts-as-an-oauth-authorization-server.md)). Personal API Keys keep working beside it.

## OAuth clients

- An app is identified to Agent Barn as an OAuth client, stored in `oauth_client`. Only public clients are supported: no client secret, `token_endpoint_auth_method` `none` (an app preferring another method is accepted when it lists `none` in `token_endpoint_auth_methods_supported`, as ChatGPT's metadata document does), the `authorization_code` grant (optionally with `refresh_token`) and `response_types` `code`. Other grant types an app lists, such as Claude.ai's `urn:ietf:params:oauth:grant-type:jwt-bearer`, are left out of what Agent Barn keeps and returns, and the token endpoint refuses them.
- Redirect URIs must be `https`, `http` on a loopback host (`localhost`, `127.0.0.1`, `[::1]`), or a desktop app's own custom scheme such as `cursor://…` (RFC 8252). `javascript`, `data`, `file`, `vbscript`, `about` and `blob` are refused, as is `http` on any other host. A URI has no fragment and is at most 2,000 characters; a client lists 1 to 10.
- A custom scheme can be claimed by any app on the device, so a code sent there could reach another app. Authorization requires PKCE, which makes such a code useless to that app, and the consent page shows where the app sends you.
- **Registration** (RFC 7591): `POST /api/v1/oauth/register` with JSON client metadata. Anyone may register; no sign-in is needed. The body is capped at 16,000 bytes (`413`). Success is `201` with a generated `client_id`; unusable metadata is `400` with `error` `invalid_redirect_uri` or `invalid_client_metadata`. Both answers carry `Cache-Control: no-store`. The route is hidden from the OpenAPI schema.
- **Rate limits**: registration and authorization requests are limited as a whole, per API process, because the API never sees a caller's own address. Registration allows a burst of 20 and then one every 10 seconds; beyond that it answers `429` with `error` `slow_down` and `Retry-After`. Authorization allows a burst of 30 and then one a second; beyond that it shows a "busy" page with `429` and `Retry-After`. The limiter is `../../api/domains/connected_apps/rate_limit.py`.
- **Client ID Metadata Documents**: a `client_id` that is an `https` URL with a path names a JSON document the app publishes. `OAuthClientService.resolve` fetches it through the public-address pin in `../../api/infrastructure/public_http.py`, without following redirects, within 5 seconds and 5,000 bytes; the document's `client_id` must equal its URL. The result is stored and fetched again once it is a day old.

## Authorization and consent

- **Authorize**: the app sends the browser to `GET /api/v1/oauth/authorize` (hidden from the OpenAPI schema) with `response_type=code`, `client_id`, `redirect_uri`, `code_challenge` and `code_challenge_method=S256`, `resource`, and optionally `state` (up to 1,024 characters) and `scope`.
- The `redirect_uri` must be one the client registered, exactly, except that a loopback redirect may use any port (RFC 8252).
- Every problem with the request is shown to the person as a `400` page and never sent back to the app, because anyone can register any redirect URI: an unknown client or unregistered redirect, a `response_type` other than `code`, PKCE missing or not `S256`, `state` over 1,024 characters, or a `resource` that is not an Organization's MCP Endpoint. Only the person's own answer on the consent page returns to the app.
- An unknown `client_id` that is not a metadata URL, such as a registration the [cleanup](#cleanup) removed after seven days unused, is explained: the app's registration has expired or is unknown, so the person removes Agent Barn from the app and connects again.
- `resource` must be exactly an existing Organization's Agent Barn MCP Endpoint, `{base}/api/v1/organizations/{organization_id}/mcp`. `{base}` is the `MCP_PUBLIC_BASE_URL` setting, or `WEB_APP_URL` when that is empty. The Organization in `resource` is the one the Connected App works in.
- Scopes: asking for `agents:read` without `agents:write` asks for read-only access; anything else, including no scope, asks for full access. Unknown scopes are ignored.
- A valid request is stored for 10 minutes and the browser goes to the web app's `/oauth/consent?request={id}`. A signed-out person logs in first and returns there.
- **Consent** uses session-only routes; a Personal API Key gets `403`. The person needs a verified email address, as for creating a Personal API Key; otherwise every consent route is `403` and the page says why, so no app gets tokens it could never use. Only a member of the request's Organization may answer (`403` otherwise), and only while the request is open (`404` once expired or answered):
  - `GET /api/v1/oauth/authorization-requests/{id}`: the app's name, whether its `client_id` is a metadata URL, the redirect origin, whether all its redirects are loopback, the requested access and the Organization.
  - `POST …/{id}/approve` with `access_mode`: read-only, or full when the app asked for full (`422` otherwise). It returns `redirect_url`, the app's redirect URI with a single-use `code` valid for 5 minutes, `state` and `iss` (RFC 9207, `{base}/api/v1/oauth`).
  - `POST …/{id}/deny`: deletes the request and returns `redirect_url` with `error=access_denied`.
- The consent page shows "Agent Barn has not verified this app's name" unless the client is a metadata document, and warns when the app only receives answers on the person's own computer.
- No web app page may be framed by another site (`X-Frame-Options: DENY`, set in `../../web/nginx/default.conf.template`); the consent and login pages also send `Content-Security-Policy: frame-ancestors 'none'`. A framed consent page would let another site trick a signed-in person into approving an app.
- Approval stages the Organization-scoped `connected_app.authorized` event for the Security Audit in the same transaction.

## Tokens

- **Token endpoint** `POST /api/v1/oauth/token` (form-encoded, hidden from the OpenAPI schema). Every answer carries `Cache-Control: no-store`; errors are `400` with `error` and `error_description`.
- `grant_type=authorization_code` needs `code`, `redirect_uri`, `client_id` and `code_verifier`; `resource`, when sent, must equal the authorized one. The code works once, for the app and redirect it was issued to, and only with the verifier matching its S256 challenge; anything else is `invalid_grant` and leaves the code unspent. Success creates the Connected App, recording the User's security stamp and replacing the User's earlier grants to that client in that Organization (see [Managing Connected Apps](#managing-connected-apps)), and returns `access_token`, `token_type` `Bearer`, `expires_in`, `refresh_token` and `scope` (`agents:read`, or `agents:read agents:write` for full access).
- Access tokens (`abo_…`) last one hour. Refresh tokens (`abr_…`) last 30 days and are replaced on every use: `grant_type=refresh_token` with `refresh_token` and `client_id` returns a new pair. Presenting a refresh token that was already exchanged or revoked revokes the whole Connected App, for as long as that token is kept: the cleanup job deletes it once it expires, 30 days after it was issued. A refresh, and any access token already issued, fails after the User's security stamp changes, for example on a password change or reset.
- Missing fields are `invalid_request`; other grant types are `unsupported_grant_type`.
- **Revocation** `POST /api/v1/oauth/revoke` (RFC 7009) with `token` and `client_id` always answers `200`. Revoking an access token ends that token; revoking a refresh token revokes the Connected App.
- Only hashes of tokens are stored.

## Using a token

- The [Agent Barn MCP Endpoint](inbound-mcp.md#authentication) accepts an access token only for the Organization it was granted in, as long as the token and the Connected App are unrevoked and unexpired, the User's email is verified and their security stamp is unchanged; otherwise `401`. The User must still be a Member (`403`). The grant's access mode limits tools as a Personal API Key's does; a write tool called with a read-only grant fails with "This app was connected with read-only access".
- Tokens are refused everywhere else, including the REST API (`401`). Authenticated calls carry the credential class `CONNECTED_APP`.

## Managing Connected Apps

- The account page lists the person's Connected Apps from `GET /api/v1/auth/me/connected-apps`: each app's name and `client_id`, its Organization, access mode, connection time and last use. Only grants an app can still use are listed: unrevoked, from the User's current security stamp, with an unused, unrevoked, unexpired refresh token. To connect another app, the section points to an Organization's Settings → AI apps ([Agent Barn MCP Endpoint](inbound-mcp.md)).
- `DELETE /api/v1/auth/me/connected-apps/{id}` revokes one of the caller's own grants (`204`, also when already revoked; `404` for anyone else's). Its tokens stop working at once. These routes take a session or a Personal API Key; a read-only key can list but not revoke.
- A user revocation stages the Organization-scoped `connected_app.revoked` Security Audit event in the same transaction. Revocation through `POST /api/v1/oauth/revoke` or refresh-token reuse records no event.
- Each code exchange creates a new Connected App and revokes the person's earlier grants to the same OAuth client in that Organization, in the same transaction, with no audit event. Exchanges for the same person, Organization and client take turns under a transaction-scoped advisory lock, so two codes redeemed at once still leave one live grant. An app that registers a new client each time it connects gets a new `client_id`, so its earlier grants stay until disconnected or until their refresh tokens expire.

## Discovery

- MCP endpoint `401` answers carry `WWW-Authenticate: Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/api/v1/organizations/{organization_id}/mcp"`.
- That document (RFC 9728) names the endpoint as `resource`, `{base}/api/v1/oauth` as its authorization server, and the two scopes. It is built from configuration without a database lookup.
- `{base}/.well-known/oauth-authorization-server/api/v1/oauth` (RFC 8414) lists the authorize, token, registration and revocation endpoints, `S256`, the `none` client authentication method, Client ID Metadata Document support and `iss` in authorization responses.
- Both documents are served by the API at the host root. The UI chart's ingress sends the two `/.well-known/` prefixes to the API Service, and the Vite dev server proxies them to the API in local development.

## Data

- `oauth_authorization`: one authorization request from the app's redirect to the code it exchanges, holding the PKCE challenge, the resource, the requested and granted access mode, the approving User and the code hash. Its `expires_at` is the request's lifetime until approval, then the code's.
- `connected_app`: the grant (User, Organization, client, access mode, the User's security stamp at grant time, revocation and last use, updated at most once a minute).
- `connected_app_token`: hashed access and refresh tokens with expiry, use and revocation times.

## Cleanup

The API chart's `oauth-purge` job runs hourly (`../../api/domains/connected_apps/purge.py`). It deletes expired authorization requests and tokens, and clients older than seven days that no Connected App or pending request uses. It needs only the product database URL.

## Source map and change impact

- `../../api/domains/connected_apps/`: models, client metadata checks, redirect matching and fetcher (`clients.py`), repository, services, tokens (`tokens.py`), routes including discovery, rate limits (`rate_limit.py`), and purge.
- `../../api/domains/auth/utils.py` (`get_authenticated_user`) and `../../api/domains/inbound_mcp/routes.py` (`get_mcp_caller`): where access tokens are accepted.
- `../../helm/agentbarn-ui/templates/ingress.yaml` (and `../../web/vite.config.mts` for local development): discovery routing.
- `../../web/src/routes/_app/oauth/consent.tsx`, `../../web/src/features/connected-apps/`: the consent page, the account page's Connected Apps section, and the connect panel shown in Organization Settings → AI apps (`../../web/src/routes/_app/dashboard/$orgId/settings/index.tsx`); `../../web/tests/e2e/oauth-consent.spec.ts`, `../../web/tests/e2e/connected-apps.spec.ts`.
- Changing the consent routes changes `../../api/developer_docs/operations-v1.json`.
- `../../api/migrations/versions/a7c3e9f41b28_add_connected_apps.py`: the four tables.
- `../../api/jobs_app.py` (schedule and time limit): the cleanup schedule.
