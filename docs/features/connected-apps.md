# Connected Apps

A Connected App is a person's OAuth grant letting one AI app act for them in one Organization through the [Agent Barn MCP Endpoint](inbound-mcp.md). Agent Barn is the authorization server ([decision](../adr/2026-12-09-agent-barn-acts-as-an-oauth-authorization-server.md)). Personal API Keys keep working beside it.

Delivery is in progress; [the epic change log](inbound-mcp/CHANGELOG.md) says which parts exist. This document describes what is built.

## OAuth clients

- An app is identified to Agent Barn as an OAuth client, stored in `oauth_client`. Only public clients are supported: no client secret, `token_endpoint_auth_method` `none`, the `authorization_code` grant (optionally with `refresh_token`) and `response_types` `code`.
- Redirect URIs must be `https`, `http` on a loopback host (`localhost`, `127.0.0.1`, `[::1]`), or a desktop app's own custom scheme such as `cursor://…` (RFC 8252). `javascript`, `data`, `file`, `vbscript`, `about` and `blob` are refused, as is `http` on any other host. A URI has no fragment and is at most 2,000 characters; a client lists 1 to 10.
- A custom scheme can be claimed by any app on the device, so a code sent there could reach another app. The authorization step, still to be built, will require PKCE, which makes such a code useless to that app, and its consent page will show where the app sends you.
- **Registration** (RFC 7591): `POST /api/v1/oauth/register` with JSON client metadata. Anyone may register; no sign-in is needed. The body is capped at 16,000 bytes (`413`). Success is `201` with a generated `client_id`; unusable metadata is `400` with `error` `invalid_redirect_uri` or `invalid_client_metadata`. Both answers carry `Cache-Control: no-store`. The route is hidden from the OpenAPI schema.
- **Client ID Metadata Documents**: a `client_id` that is an `https` URL with a path names a JSON document the app publishes. `OAuthClientService.resolve` fetches it through the public-address pin in `../../api/infrastructure/public_http.py`, without following redirects, within 5 seconds and 5,000 bytes; the document's `client_id` must equal its URL. The result is stored and fetched again once it is a day old.

## Data

- `oauth_authorization`: one authorization request from the app's redirect to the code it exchanges, holding the PKCE challenge, the resource, the requested and granted access mode and the code hash.
- `connected_app`: the grant (User, Organization, client, access mode, security stamp, revocation and last use).
- `connected_app_token`: hashed access and refresh tokens with expiry, use and revocation times.

## Cleanup

The API chart's `oauth-purge` CronJob runs hourly (`../../api/domains/connected_apps/purge.py`). It deletes expired authorization requests and tokens, and clients older than seven days that no Connected App or pending request uses. It needs only the product database URL.

## Source map and change impact

- `../../api/domains/connected_apps/`: models, client metadata checks and fetcher (`clients.py`), repository, service, routes and purge.
- `../../api/migrations/versions/a7c3e9f41b28_add_connected_apps.py`: the four tables.
- `../../helm/agentbarn-api/templates/oauth-purge-cronjob.yaml`: the cleanup schedule.
