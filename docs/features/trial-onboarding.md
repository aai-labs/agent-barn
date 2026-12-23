# Trial onboarding

## Read when

Read before changing self-signup, Trial Organizations, Trial Credit, the onboarding
pages, or what a new user's Agent is set up with. A trial is an Organization on the Free
Tier; Tiers themselves are in [Tiers](tiers.md).

## Role in the system

Someone new signs in with Google, then chooses a ready-made assistant or configures
an Agent of their own. Signing in, the account, and the Trial Organization are described
in [Identity and Organizations](identity-and-organizations.md#google-sign-in-and-self-signup);
the shared bot and account linking in the AF-367 entry of the
[Communications change log](communications/CHANGELOG.md).

## Flow

`/login` and `/signup` share a welcome screen with Google sign-in followed by the
email and password login form, visible by default. Google is the only way to sign up.
Forgot, set, and reset password pages share its two-pane frame and return
to the welcome screen. Google failures return to their origin
with an explanation and nothing created.

Before the choices appear, a branded waiting screen loads onboarding status and
selects the trial Organization. It shows an animated mark and rotating previews of
the setup choices, respects reduced motion, and advances as soon as data is ready.
This stage does not create or start an Agent; errors retain the setup retry screen.
After completion, the ready screen retains this visit's setup summary and navigation
targets: the refreshed API status no longer includes the trial setup details.

After sign-in, `/onboarding` uses five steps: **Signed in → Choose how to start →
Connect Telegram or Set up your agent → Connect Gmail → You're ready**. Signed in is
already complete. While subscriptions are available, or for an Organization on none,
**Choose your tier** comes before Choose how to start, in the same place on the rail: the
offered Tiers, with continuing on Free, subscribing to a paid Tier (through Stripe's Checkout,
or a demo payment where the deployment allows it), or booking a call for a contact-only one. A
Tier picked on the pricing page (`?tier=`) is named and highlighted. Stripe sends the user back
to `/onboarding?subscription=started`, which waits for the subscription to arrive before going
on; an Organization that already has a subscription skips the step. See
[Tiers](tiers.md#free-and-sign-up).
The frame shows a step rail on desktop and compact progress on small screens; Trial
Credit appears in the desktop rail.

Someone a page sent to sign in arrives at `/onboarding?next={path}` (see
[Identity and Organizations](identity-and-organizations.md#authentication-flows)). Once completion is recorded, every
exit opens that page instead of the dashboard, Web Chat or the ready screen, and a finished user
opening onboarding is sent there too. The tab keeps it in session storage until then, so it
survives the return from Stripe, whose address no longer carries it. A `next` that points back
into onboarding, as signing in again partway through gives, is replaced by its own `next`, or
dropped in favour of the page kept earlier: onboarding never returns to itself.

1. **Choose how to start**. Quick start is recommended and preselected. Build my own
   lets the user choose their Agent's name, runtime, template and model; it is offered only
   when the Organization's Tier includes custom agents, so not on Free. The trial's
   Agent limit is shown when available. Opening onboarding creates no Agent.
   **I'll do this later** records completion and opens the dashboard without creating
   an Agent. The user can hire from the dashboard whenever ready.
   Both ready-made and custom hiring remain available from the dashboard afterward
   while the Organization remains on a trial;
   see [Hiring choices](agents.md#hiring-choices) for trial capacity and retry behavior.
2. **Quick start: Connect Telegram**. Only after Continue does the UI call
   `POST /onboarding/agent`. Each call does what is still missing: creates a Hermes
   Agent from `general-purpose`, names it like the hire dialog, gives it an enabled
   Agent Barn Telegram Connection before starting, and starts it if stopped or failed.
   The shared bot is the free trial's way to try the Agent: an Organization that is no
   longer a trial, such as one that subscribed in the tier step, gets its Agent without
   the Connection, and the rail's step reads **Set up your assistant** instead. After setup
   it goes to Connect Gmail when its Tier includes integrations, then to Web Chat; the
   rail's credit card names the paid Tier instead of Free trial.
   Setup failures show an explanation and Try again. **I'll do this later** records
   completion and opens the dashboard, preserving any Agent already created.
   Setup status refreshes after a failed request so an Agent created before the
   failure can also be opened in Web Chat through **Skip, I'll chat on the web**.
   If saving completion fails, retrying an exit saves completion only.

   Once running, the step mints a link token. Open in Telegram is a plain link; desktop
   users can also scan its QR code. Status polling detects either route without a
   browser click. Pressing Start links the account; expired 10-minute tokens are
   replaced. Only links opened from this step show an expiry warning; unopened
   links refresh silently. Account polling stops once linking succeeds.
   Already-linked users can Continue. **Skip, I'll chat on the web** leads,
   through the Gmail step, to this Agent's Web Chat without requiring a Telegram link.
3. **Build my own: Set up your agent**. The wizard shares the hire dialog's form logic
   and ordinary create/start calls, including template-required Skills, group choices,
   credential validation, model inheritance and Hermes command approval. No quick-start
   Agent or Telegram Connection is created. A failed start retries the created Agent
   rather than consuming another trial slot. Back is available before creation.
   Templates are paginated in groups of six full cards, without an inner scrolling
   area. Previous/Next controls show the visible range; browsing preserves the selection,
   with the selected Template named below the grid.
   Template pages request six items from the API and use its total, so catalogs
   beyond the first API page remain reachable. The selected Template version,
   generated name, required Skills, and entered credentials persist while browsing.
   **I'll do this later** is also available here when no hire/start request is in flight;
   it creates no Agent and preserves any Agent already created by a failed start.
4. **Connect Gmail** (optional, both paths, and only when the Tier includes integrations;
   otherwise every way into it goes where it would have led). Once the Agent exists, the user can give it
   read-only Gmail with a Google app password, or **Skip** to the ready screen;
   **I'll do this later** records completion and opens the dashboard. Connecting uses the
   agent settings calls: stop the Agent if it is running, save the
   `gmail_app_password` credential, check the sign-in with the integration validate
   endpoint, and start the Agent again. Updates don't check credentials with the
   provider, so a password Gmail rejects is removed again before the restart and the
   step explains why; a failed restart offers Try again, which only starts the Agent.
   Telegram's **Skip, I'll chat on the web** still comes here, and every way out of this
   step then opens Web Chat instead of the ready screen or dashboard. When setting up the
   Agent failed, that skip goes straight to Web Chat. One-click Gmail sign-in is not offered here or anywhere else until the
   Google app is verified; see [Google OAuth](integrations.md#google-oauth).
5. **You're ready**. Finishing or skipping the Gmail step records `user.onboarding_completed_at`
   through `POST /onboarding/complete`. The first completion also emits `user.onboarding.completed`
   for product analytics, and so does every exit that records completion, such as
   **I'll do this later** or **Skip, I'll chat on the web**; a repeat writes and emits nothing. A completion failure retries only that save,
   without creating or starting another Agent. Quick start makes Go to dashboard
   the primary action, with Open Telegram as a secondary link that opens separately;
   Build my own offers Web Chat and a link to configure channels.

Returning with an existing Agent keeps that Agent: one with the shared Telegram
Connection can resume Quick start, while a custom Agent can finish and return to the
dashboard for any remaining setup. Neither recovery path hires another Agent.

All create, start and linking calls run as the current user in the trial Organization,
through the dashboard's existing authorization and validation. No API or schema changes
are required by the wizard.

`GET /onboarding` reports whether onboarding is still required: only for a self-signed-up
user who has not finished, acting in the first Organization they created. Everyone else —
invited and Platform-provisioned users, and anyone who finished — gets
`required: false`, and the web app sends them to the dashboard. `/dashboard` sends a
self-signed-up user back to `/onboarding` until they finish.

## Trials

| Rule | Where |
| --- | --- |
| A trial is the Free Tier: sign-up puts it on Free, with Free's one-time credit as its Trial Credit and Free's Agent limit. Sign-up is closed while Free isn't offered or grants no credit | `../../api/domains/auth/google_sign_in.py`, [Tiers](tiers.md#free-and-sign-up) |
| One trial per email inbox, ever: signup records a hash of the normalised address in `trial_grant` (lowercased, any `+tag` dropped, and for Gmail dots dropped and googlemail.com read as gmail.com), kept when the account is deleted; a recorded address, or one recorded before normalisation by its lowercased form, gets an Organization on none when there is a paid Tier to subscribe to, and is otherwise refused (`?error=trial_used`) with nothing created | `../../api/domains/auth/google_sign_in.py`, `TrialSettingsService` |
| A self-signed-up user creates no Organizations until their trial has ended (`user.trial_ended_at`), by a credit purchase, a subscription or a Platform Administrator, so deleting the trial unlocks nothing; nor does anyone owning an active Trial Organization (403; the selector hides the option). Once it has ended, every Organization they create runs on Credit, starting with none, and on the none Tier while a paid Tier can be subscribed to ([Tiers](tiers.md#free-and-sign-up)), as does every Organization created by anyone a Platform Administrator didn't set up, except that an invited member whose address never had a trial gets one as their first Organization ([Credit](credit.md)). Those trials skip onboarding, which is for self-signups | `OrganizationService.create_organization_for_current_user` |
| A Trial Organization runs at most the platform's trial agent limit, unless a Platform Administrator set its own [Agent Limit](identity-and-organizations.md#agent-limit), counted under a lock as an Agent is stored (409). The limit applies to existing trials at once; a trial over a lowered limit keeps its Agents but hires no more | `AgentRepository.create_with_creator_access`, `AgentService.create_agent` |
| At most the platform's cap on active trials exist at once, counted under a lock at sign-up; a sign-up past it is refused (`?error=trials_full`) with nothing created or recorded, so the address can come back. Ending, expiring or deleting a trial frees its place; no cap is the default | `GoogleSignInService._sign_up`, `TrialSettingsService.trials_full` |
| Platform Administrators choose which email domains may start a trial: any (the default), every domain but the blocklist, or only the allowlist. A listed domain also covers its subdomains. A refused domain is turned away (`?error=domain_not_allowed`) with nothing created or recorded; with **Still allow paid sign-up** on and a paid Tier to subscribe to, it gets an Organization on none instead. An invited member with a refused domain gets the same outcome for their first Organization: 403, or one on Credit with no trial. Existing accounts always sign in | `TrialSettingsRead.domain_allowed`, `GoogleSignInService._sign_up`, `OrganizationService.create_organization_for_current_user` |
| Trial Credit is a one-off Model Spend Limit: the first grant on the Organization's [Credit](credit.md) ledger | [Costs](costs.md#organization-llm-budgets) |
| A trial whose credit runs out is expired (`trial_expired_at`, `organization.trial.expired`) when its budget-exhausted alert is delivered: it keeps its Agents and stays a trial, but no longer counts as active. A Platform Administrator raising its credit makes it active again (if still spent, the next alert expires it again). Buying credit converts it (or any trial) into an ordinary Organization that stays on Credit | `OrganizationTrialExpiryHandler`, `OrganizationService.convert_trial` |
| A Platform Administrator ends a trial, choosing the spend limit and renewal window it goes on to; it leaves Free and becomes platform-managed. Subscribing to a paid Tier also ends it, moving it onto that Tier | `POST /platform/organizations/{id}/end-trial` with `{budget_usd, budget_duration}`, the platform Organization page; [Tiers](tiers.md#subscriptions) |

Platform Administrators enable or disable self-signup and set the Trial Credit for new trials, the trial agent limit and
the cap on active trials on the platform settings page under **Signup & trials** (`GET`/`PUT
/platform/settings/trial`). Signup and the cap are a singleton row, and each of them that
moves is audited as `platform.trial_settings.changed`, a removed cap as `null`. The Trial
Credit and agent limit are the Free Tier's, so this page changes them through the Tier
catalog, as **Tiers** does: audited as `platform.tier.changed`, and a lower agent limit
holds what Free no longer covers ([Tier Holds](tiers.md#tier-holds)). The read also says
whether Free is offered (`free_tier_offered`) and whether there is a Tier for self-signup
(`signup_tier_available`): Free with Agent Barn Telegram configured, or a paid Tier that
can be purchased through an active subscription provider. If neither is available, enabling
self-signup returns 400 and the page disables the switch while signup is off. The write
checks availability again under lock. Withdrawing the last usable Tier leaves the signup
setting as it was. The page warns that new users will be turned away while it remains on
without a usable Tier, and shows how many trials are active.
The **Sign-up domains** card on the same page edits `signup_domain_mode` (`any`,
`blocklist`, `allowlist`), `blocked_domains`, `allowed_domains` and
`refused_domains_may_subscribe`, each audited the same way, except that a list's Event
carries how many domains were added and removed and names up to 20 of each, since two
whole lists can outgrow the Event payload. Lists are stored lowercased, sorted, without
duplicates and in ASCII (an internationalised domain as punycode, which an address in
either form matches); an entry that isn't a domain, or more than 1,000 distinct domains,
is refused (422). The blocklist starts with common free email providers, stored with the
settings so administrators can add or remove any of them without a release. It only
deters: a Google account can carry an address at any domain, so the allowlist is the
mode that actually restricts sign-up. Allowing only listed domains with none listed is refused (400).
Until the first save, self-signup is disabled and there is no cap; the credit and limit are
Free's seeded $10 and one Agent. Self-signup requires positive Trial Credit.
Updates validate the combined settings first: administrators may enable signup and set
credit in one save, or disable signup and clear credit together. Signup is turned off
before the credit changes and anything else is stored after it, so signup is never open on
no credit. Zero
credit is refused while signup remains enabled; negative or non-finite credit is always
refused. Signup
reads its enabled state and credit together and holds them stable until trial creation
commits. Changes apply without a restart. An active trial is any Organization still
on a trial whose credit has not run out. An existing trial's spend limit is changed on
its Organization page, like any other Organization's; the platform
Organizations list marks trials.

An Owner may delete their Trial Organization (after deleting its Agents). The delete
dialog warns that this ends the free trial for good: the address keeps its trial grant and
the user stays unable to create Organizations and receives no automatic replacement until
someone invites them to an Organization or a Platform Administrator ends their trial restriction.

Ending a trial (409 for an Organization that is not one) stores the chosen spend limit
through the ordinary spend-limit path, then lifts the agent limit and, by recording
`trial_ended_at` on the trial's creator, their Organization-creation block, recording
`organization.trial.ended`. If the proxy can't take the new limit yet, the limit is still
saved for the reconciler and the trial still ends; the administrator gets the usual "saved,
not applied yet" 502. A trial is never left half-ended on a renewing budget. The trial's
spend so far counts against its first renewing period, for the team and its Agents' keys
alike, until their shared renewal (see [Costs](costs.md#organization-llm-budgets)). The
owner is not notified, and a trial cannot be restarted.

Signup is off unless a Platform Administrator enables it and the environment has Agent Barn's
Telegram bot configured (`AGENTBARN_TELEGRAM_BOT_TOKEN` and `_USERNAME`), because Quick start uses it (`?error=signup_closed` otherwise); existing users can always sign in with
Google. If setting up an Agent fails anyway (say the bot was removed later), onboarding
shows the API's reason with "Try again", and the API logs it. Signup policy and Trial
Credit are database-owned settings; deployment environment variables and Helm values
do not control them.

Organization invitations are emailed only: the API returns no set-password link to whoever
invites (`invite_link` is always null on Organization routes), so nobody can enroll an
address whose inbox they don't read. Platform Administrator provisioning still returns its
link.

There are no rate limits on the sign-in routes. In the shared cluster, Traefik sits
behind MetalLB with `externalTrafficPolicy: Cluster`, so the API never sees a visitor's
own address, and a per-address limit would throttle everyone together.

## Source map

| Concern | Source |
| --- | --- |
| Onboarding status and Agent setup | `../../api/domains/onboarding/service.py`, `../../api/domains/onboarding/routes.py` |
| Trial settings | `../../api/domains/onboarding/settings_service.py`, `../../api/domains/onboarding/repository.py` |
| Onboarding UI | `../../web/src/features/onboarding/`, `../../web/src/routes/_app/onboarding.tsx`, `../../web/src/routes/_auth/signup.tsx` |
| Tests | `../../api/tests/integration/test_onboarding.py`, `../../api/tests/integration/test_trial_organizations.py`, `../../api/tests/integration/test_platform_trial_settings.py`, `../../web/tests/e2e/trial-onboarding.spec.ts`, `../../web/tests/e2e/platform-trials.spec.ts` |

## Change impact

The Agent a trial gets is the hire dialog's choice made for the user: changing the template,
runtime or naming here should stay consistent with it. Hermes and OpenClaw are both
first-class; trials start on Hermes only because the Agent is created for the user, and the
Agent Barn Telegram Connection works on both.

The dashboard ready-made option reuses the Telegram and completion steps in a
dialog after an explicit **Hire assistant** confirmation. It provisions a new Agent
through ordinary scoped Agent/Connection APIs and leaves onboarding completion
unchanged; see [Hiring choices](agents.md#hiring-choices).
