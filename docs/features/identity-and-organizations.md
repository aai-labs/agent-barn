# Identity and Organizations

## Read when

Read before changing login, Google sign-in, self-signup, token refresh, password/invite flows, current-user context, organization selection, roles, membership, global user administration, or tenant isolation.

## Role in the system

Authentication establishes a user and membership context; Organization is the tenancy boundary used by services and the UI to scope product data. Platform administration and organization administration have separate authority rules.

## Authorization invariants

- Organization Roles are the fixed `OWNER`, `ADMIN`, and `MEMBER` enum values persisted directly on Membership; current APIs expose those stable names.
- A user has at most one membership per organization, and the database permits at most one owner membership per organization. Normal creation and transfer flows establish an owner, but global user deletion can leave an organization without one.
- Ordinary Organization and Membership capabilities resolve the Membership's current Organization Role through the immutable code-owned Permission mapping. Organization deletion, ownership transfer, and sensitive Admin changes remain protected Organization Owner governance invariants.
- Organization Roles do not grant per-Agent operations to Members. Organization Owner/Admin have implicit Agent Owner authority; Organization Members receive Agent authority through explicit Agent Access Roles.
- Organization-scoped routes carry the active organization in the URL. A route without an `organization_id` path parameter has no active Organization.
- Org-scoped routes require real membership in the selected organization, including for Platform Administrators. Platform Administrator authority is reserved for platform routes.
- Cross-organization resource access is intentionally hidden with 404 for tenant-owned entities; known but unauthorized organization administration uses 403.
- Agent Barn has no default Organization. Platform-owned resources are global Platform Resources, not Organization-owned rows. Any organization with active agents must remove them before deletion.
- Platform routes accept authority from an authenticated user session or a Personal API Key belonging to a current Platform Administrator; the Platform Usage reads (`GET /platform/usage…`) also accept a current Platform Viewer's. Service and runtime credentials remain excluded.
- Platform Administrators can list users and organizations, provision pending users with an initial Organization, resend pending-user invitations, and grant or revoke Platform Privilege. Platform password reset, account deletion, and platform-level Organization creation/deletion are not supported.
- A Platform Administrator may grant or revoke **Platform Viewer**, which reads the Platform Usage page and nothing else on the platform, with the same 1–1000 character reason, audited as `platform.user_viewer.granted` / `.revoked`; see [Platform Usage](platform-usage.md).
- Platform Privilege changes require a 1–1000 character reason, reject no-op changes, prohibit self-revocation, and cannot remove the final Platform Administrator. The user-state change and Platform-scoped Domain Event commit atomically.

## Authentication flows

Access tokens are signed JWTs. Refresh tokens are opaque persisted values tied to the user's security stamp. Login returns both and writes the refresh token cookie. Refresh accepts the request token or cookie, validates persistence/expiry/stamp, revokes the used token, and rotates the pair.

Personal API Keys are opaque User-owned Bearer credentials. Their hashes, access modes, optional expiry, revocation, and issue-time security stamps are persisted. The complete key is shown once. A key acts through the User's current Memberships and Agent Access; read-only mode blocks mutations. Full-access keys may issue or revoke the same User's keys. Password changes and resets invalidate keys issued under the prior security stamp. The platform API accepts a Platform Administrator's key, while Organization routes still require real Membership.

A signed-in page whose session ended sends the browser to `/login?next={path}`. Password login and Google sign-in (`/auth/google/start?next=`, carried in the signed state) both return to that path afterwards. `/signup` takes `next` too, and when a parameter is repeated only its first value counts. Only a path on the web app is honoured: one starting with a single `/`, without backslashes or control characters, at most 2,048 characters; anything else lands on `/dashboard`. `next` never carries the page's URL fragment, which can hold a secret such as a [Slack Link](slack-links.md)'s: for the Slack Link page only, the fragment is kept in that browser tab's `sessionStorage` instead, for that exact path and at most 15 minutes, until the page reads it back. Any other page's fragment is dropped, and so is a kept one when another page's session ends in that tab.

Connected App access tokens (`abo_…`, credential class `CONNECTED_APP`) are accepted only by the Agent Barn MCP Endpoint of the Organization they were granted for; REST routes reject them. Like keys, they stop working when the User's security stamp changes. See [Connected Apps](connected-apps.md#tokens).

A signed-in User changes their own name from the Account page's Profile section (`POST /auth/me` with `full_name`; trimmed, 1–200 characters, and the only field accepted). Email is not editable there. Google sign-in sets the name from the Google profile when it creates the account, and when a pending invitee with no name first signs in with Google; it never overwrites a name already set.

Password change/reset updates the security stamp so existing refresh tokens fail later validation. Logout clears the browser cookie but does not revoke a separately held persisted refresh token.

Accounts enter through Google sign-in (self-signup), Platform Administrator provisioning, or organization invitation. Password self-registration (`POST /auth/signup`) stays disabled. Platform provisioning atomically creates a pending User, their initial Organization, their Owner Membership, and a one-time set-password token; the invitation email is sent only after commit. The Platform Administrator never chooses or learns the user's password. Reset/invite tokens are stored as hashes, expire, and are marked used after successful enrollment/reset. Resending an invitation rotates the token so prior links stop working.

The public welcome and password page layout is described in
[Trial onboarding](trial-onboarding.md#flow). `/login` and `/signup` offer the same
Google and email login choices; password self-registration remains disabled.

### Google sign-in and self-signup

`GET /auth/google/start?origin=signup|login` redirects to Google's OpenID Connect consent screen, asking only for `openid email profile`, with the shared `GOOGLE_CLOUD_CLIENT_ID`. `<WEB_APP_URL>/api/v1/auth/google/callback` must be registered on that client. The signed `state` carries a nonce that is also set as a short-lived, single-use, path-scoped `SameSite=Lax` cookie; the callback requires both, so a callback cannot be replayed or used to sign someone else in. The callback redeems the code server-side and checks the id_token's issuer, audience, and expiry (the token comes straight from Google's token endpoint over TLS, so its signature is not checked).

The callback resolves the account by Google account id first, then by email ignoring case:

- An unverified Google address neither creates an account nor signs in to one.
- An existing account is linked to the Google account. A pending invitee is enrolled — verified, with their invitation links retired — as if they had followed the link.
- An unknown address whose email domain the platform refuses ([Trial onboarding](trial-onboarding.md#trials)) is refused with `?error=domain_not_allowed`, or, when the platform still allows paid sign-up and there is a paid Tier to subscribe to, gets an Organization on the none Tier.
- An address that has already had a trial, even one whose account was deleted, gets an Organization on the none Tier when there is a paid Tier to subscribe to, and is otherwise refused with `?error=trial_used`. See [Tiers](tiers.md#free-and-sign-up), which also covers `?tier=` on `/signup` and `GET /auth/google/start`.
- An unknown address, when self-signup is enabled in platform settings (it is off by default; see [Trial onboarding](trial-onboarding.md#trials)), creates a verified User marked `signed_up_at`, their trial Organization on the Free Tier, and their Owner Membership in one transaction, together with the `user.signed_up` (`method: google`) and `organization.created` Domain Events, then provisions the Organization's LiteLLM team. Enrolling a pending invitee through Google emits `user.signed_up` with `method: invite`. Google-only accounts hold an unusable password hash, as invitees do until they enroll.

Success starts a session like password login: the refresh-token cookie, which the web app trades for an access token. The browser lands on `/onboarding` while a self-signed-up user has not finished onboarding, with the page that sent them to log in as `?next=` ([where onboarding ends](trial-onboarding.md#flow)); otherwise on that page, or `/dashboard`. Failure returns to the starting page with `?error=cancelled|failed|unavailable|unverified|signup_closed|trial_used|trials_full|domain_not_allowed`, keeping `next`, and nothing created. Only a callback whose state can't be read (forged, expired, or started in another browser) loses `next`, since it is unknown. Trial onboarding itself is described in [Trial onboarding](trial-onboarding.md).

## Organization creation and membership flows

Any authenticated user, including a Platform Administrator, creates an Organization through `POST /organizations` using only a name and optional description — except a self-signed-up user whose trial a Platform Administrator has not ended (`trial_ended_at` unset, even after deleting the trial) and the Owner of an active Trial Organization, who are refused with 403; the selector hides the option for them. The server records that user as the immutable Organization Creator, creates their Owner Membership in the same transaction, and applies the platform default model configuration. Organizations created on Credit may land on the none Tier until they subscribe ([Tiers](tiers.md#free-and-sign-up)). The configurable per-creator limit defaults to five non-deleted Organizations; Platform Privilege does not bypass it. A Platform-provisioned user's initial Organization follows the same creator and default-model rules and counts toward that limit.

Organization Owners and Admins can rename their Organization from its management page. The name editor trims surrounding whitespace and accepts 3–255 characters; saving refreshes the detail and membership-derived Organization selector.

Self-signup creates a **Trial Organization** (`is_trial`), at most one per email address and, when Platform Administrators set a cap, only while fewer trials than the cap are active: it runs up to the platform's trial agent limit on a one-off spend limit set from the platform's trial credit. A Platform Administrator ends a trial with `POST /platform/organizations/{id}/end-trial`, giving the spend limit and window it moves to; its Agent Limit then follows the default for Organizations (unless one was set for it), its owner's Organization-creation block is lifted, and records `organization.trial.ended`. See [Trial onboarding](trial-onboarding.md#trials).

Migration `d72b85f19c40` performs a one-time backfill for existing verified,
non-platform accounts that never self-signed up and have no Memberships. Each
eligible account receives a personally named ordinary Organization and its Owner
Membership atomically, with immutable Creator provenance and the deployment's
model/spend defaults, subject to the existing Organization creation limit. Existing
Memberships, invitations, platform accounts and all self-signup accounts are untouched.
It creates no Agent or Trial Grant and makes no external provisioning calls. A
rollback retains these Organizations because they may now own user work. New
signups and invitations continue through their existing provisioning paths.
There is no automatic Organization-creation endpoint or dashboard write.

Runtime creation paths provision an Organization-scoped LiteLLM team after commit when the proxy is configured. Backfilled Organizations use the existing reconciliation/first-Agent-key provisioning paths. Team identity, reconciliation, and the platform-administered spend ceiling stored on the Organization are owned by [Costs](costs.md#organization-llm-budgets).

Organization Name is a mutable display label and is intentionally not globally unique. Platform View disambiguates same-named Organizations with owner identity and Organization ID, and its allowlisted Organization detail projection exposes immutable Creator identity without exposing Organization configuration. A separate globally unique human-facing handle is deferred until a URL, CLI, API, or support workflow requires one.

Legacy Organizations backfill Organization Creator from their current Owner Membership. A genuinely ownerless legacy Organization retains an unknown creator instead of inventing provenance.

Membership list, invite, role-update, and removal workflows require their corresponding Organization Permissions through real membership; seeded Owner/Admin roles receive them. Organization invitations and resends are delivered only by email: the add-member and resend-invite responses keep their `invite_link` field for v1 compatibility but always return null, so an inviter cannot enroll an address they don't control. Owner-only rules protect ownership and sensitive Admin operations. Removing a pending Member also revokes outstanding invite/reset links.

The UI resolves Organization View from `/dashboard/[orgId]`; Platform View lives at `/dashboard/platform` and has no active Organization. A signed-in user with no Membership lands on Platform View if they are a Platform Administrator. Backfilled users enter their Organization through their persisted Membership. An ordinary user who genuinely has no Membership sees a read-only explanation and invitation guidance; no Organization is created by visiting the dashboard. The old `/no-organization` URL redirects to `/dashboard` to resolve current Memberships. The Organization selector is always membership-derived—even for Platform Administrators—and exposes self-service creation to every authenticated user. Platform-wide Organization results are never injected into the selector. Remembered organization state is only a navigation fallback for returning to Organization View. Organization-scoped hooks include the organization ID in API URLs. Organization switching removes known organization-scoped query caches because those keys are not organization-dimensioned.

### Agent Limit

Every Organization has an Agent Limit: how many live Agents it may run. Bots
take no place in it, as they run in their Parent Agent's pod ([Agent Bots](agent-bots.md)). It is the
Organization's own `agent_limit` when a Platform Administrator has set one
(`PUT /platform/organizations/{id}/agent-limit`, audited as
`organization.agent_limit.changed`), otherwise its [Tier](tiers.md#an-organizations-tier)'s
when it is on one, otherwise the trial setting for a Trial Organization or the platform's
default Agent limit for any other. That default is a platform setting
(`GET`/`PUT /platform/settings/organizations`, the Organizations section of the platform
settings page, audited as `platform.organization_settings.changed`); until a Platform
Administrator saves one it is the deployment's `ORGANIZATION_DEFAULT_AGENT_LIMIT` (unset:
10). Every Organization therefore has a limit. It is checked when
an Agent is hired, and again under a lock when the Agent is stored, so two concurrent hires
cannot both take the last place. An Agent on a [Tier Hold](tiers.md#tier-holds) takes no
place. Lowering the limit never removes Agents and holds none by itself; it only refuses new
hires. Only a Tier holds Agents. Members read the limit in force on the Organization read, which the hire dialog
uses to say so before the form.

### Bot Limit

Every Organization also has a Bot Limit: how many live Bots each of its Parent Agents may
hold ([Agent Bots](agent-bots.md)). It is layered like the Agent Limit: the Organization's own
`bot_limit` when a Platform Administrator has set one (`PUT
/platform/organizations/{id}/bot-limit`, the **Bots** card on the Platform Organization page,
audited as `organization.bot_limit.changed`), otherwise its Tier's `bot_limit`, otherwise the
platform's `default_bot_limit` (the same Organizations settings, 5 until saved). There is no
trial layer: a trial is on the Free Tier. Every layer is 0 to 10, as a Bot's slot names its
ports (trigger `8100 + slot`, OpenClaw live `8110 + slot`); more needs a new port layout. It
is checked when a Bot is added. Lowering it never removes or holds Bots; a Parent Agent over
it keeps them and can't add another. Members read the limit in force as `bot_limit` on the
Organization read, which the Bot switcher and New bot dialog use; the Platform read carries
the Organization's own `bot_limit` and `bot_limit_in_force`.

## Source map

| Concern                               | Authoritative source                                                                                                                                                                                                                                                                                  |
| ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Auth storage and current-user context | `../../api/domains/auth/models.py`                                                                                                                                                                                                                                                                          |
| Token and enrollment workflows        | `../../api/domains/auth/service.py`, `../../api/domains/auth/routes.py`                                                                                                                                                                                                                                           |
| Google sign-in and self-signup        | `../../api/domains/auth/google_sign_in.py`, `../../api/infrastructure/google/identity.py`, `../../api/tests/integration/test_google_sign_in.py` |
| Bearer and active-org resolution      | `../../api/domains/auth/utils.py`                                                                                                                                                                                                                                                                           |
| Platform Administrator authority      | `../../api/domains/platform_admin/service.py`                                                                                                                                                                                                                                                                |
| Platform user onboarding, listing, and privilege administration | `../../api/domains/users/service.py`, `../../api/domains/users/repository.py`, `../../api/domains/users/routes.py` |
| Organization policy                   | `../../api/domains/organizations/service.py`                                                                                                                                                                                                                                                                |
| Membership roles and constraints      | `../../api/domains/users/organization_users/models.py`                                                                                                                                                                                                                                                      |
| Organization Role and Permission policy | `../../api/domains/rbac/catalog.py`, `../../api/domains/rbac/policy.py`                                                                                                                                                    |
| Agent Permission and Access Role persistence | `../../api/domains/rbac/models.py`, `../../api/domains/rbac/repository.py`, `../../api/domains/rbac/seeder.py` |
| Membership workflows                  | `../../api/domains/users/organization_users/service.py`                                                                                                                                                                                                                                                     |
| UI user gate                          | `../../web/src/auth/providers/user-context-provider.tsx`                                                                                                                                                                                                                                                     |
| UI organization context               | `../../web/src/features/organizations/providers/organization-provider.tsx`                                                                                                                                                                                                                                   |
| Isolation and auth tests              | `../../api/tests/integration/test_cross_org_isolation.py`, `../../api/tests/integration/test_tenant_resolution.py`, `../../api/tests/integration/test_auth.py`, `../../api/tests/integration/test_auth_flow_extended.py`, `../../api/tests/integration/test_organizations.py`, `../../api/tests/integration/test_organization_members.py` |

## Related decisions

- [`2026-07-17-explicit-organization-context.md`](../adr/2026-07-17-explicit-organization-context.md)
- [`2026-07-21-separate-organization-and-agent-access-roles.md`](../adr/2026-07-21-separate-organization-and-agent-access-roles.md)
- [`2026-07-30-platform-oversight-without-organization-access.md`](../adr/2026-07-30-platform-oversight-without-organization-access.md)
- [`2026-07-30-explicit-platform-and-organization-event-scopes.md`](../adr/2026-07-30-explicit-platform-and-organization-event-scopes.md)

## Change impact

Authorization changes require tenant-isolation, membership, Platform Administrator, and organization tests. Token changes affect API routes, auth interceptors, cookies, security-stamp behavior, and Playwright login/session mocks. New organization-scoped UI query families must participate in safe cache isolation or include organization identity in their keys.
