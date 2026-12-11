# Product analytics

## Read when

Read this before you change which business events reach PostHog, what they carry, how users and Installations are identified, or how analytics is switched on.

## Role in the system

Product analytics forwards selected Domain Events to PostHog, in the Agent Barn project shared with the agentbarn.dev website. It is a Domain Event consumer: the `product_analytics.posthog` Event Handler receives committed events through the outbox. Services contain no analytics calls. Every Agent Barn Installation reports, including customer self-hosted ones, and each one can be told apart.

## Invariants

- **On switch.** Analytics is on by default when a project token is set; `ANALYTICS_ENABLED=false` opts out. A blank `ANALYTICS_ENABLED` counts as off in Config; Helmfile treats blank as unset and uses the on default. When it is off, the handler completes every delivery without sending anything. Config, Helm, Helmfile, and deployment installs default it to on. Staging and local development stacks report to the real project too: staging under its own `installation_name`, local stacks as `installation_environment=local`. Only tests turn it off. Per-deployment defaults and the opt-out are in [`../guidelines/operations.md`](../guidelines/operations.md#product-analytics).
- **Who an event is attributed to.**
  - Only events with a human actor (Membership or User) are sent. System and Runtime actors are skipped, with two exceptions:
    - Hourly message counts (see [Message counts](#message-counts)) have no person and are attributed to the Installation.
    - `organization.llm_budget.exhausted`, raised by the budget-alert job as a System actor, is attributed to the Organization's creator (`created_by_user_id`), so running out of trial credit lands on the trial user's timeline. It is skipped when the Organization is gone or has no recorded creator.
  - `distinct_id` is the acting user's UUID.
  - A Membership actor is resolved only within the event's Organization.
  - A member who removed themselves is attributed through the event's `user_id`.
  - An actor that can no longer be resolved is skipped and logged.
- **What an event carries.**
  - Only allowlisted identifiers and safe fields (see [Events](#events)).
  - Names, display snapshots, and changed values are never sent.
  - User email and name are never sent. Human actors are identified only by their user UUID; there is no user-details setting.
- **Installation name and environment.** Every event carries `installation_name` and `installation_environment`, derived from `WEB_APP_URL` with no configuration:
  - **local** (a developer machine: an empty or malformed host, `localhost`, `*.localhost`, or a loopback or unspecified IP such as `127.0.0.1`, `::1` or `0.0.0.0`): `installation_name` is `local-<first 8 characters of the Installation id>`, for example `local-02012e58`, and `installation_environment` is `local`.
  - **remote** (every other host, including `*.local`, private IPs and intranet names): `installation_name` is the host, lowercased with any trailing dot removed, for example `app.agentbarn.dev`, `agentbarn.local` or `10.0.5.20`, and `installation_environment` is `remote`. So a customer on an internal network appears under its own name. A developer stack whose `WEB_APP_URL` is not localhost also appears as remote.
  - Filter or break down by these event properties without Group Analytics. For example, `installation_environment = remote` excludes stacks labelled local, and `installation_name = app.agentbarn.dev` shows one Installation.
- **Groups.** Every event belongs to the `installation` group, keyed by the Installation id and named with the same value as `installation_name`.
  - Organization-scoped events also belong to the `organization` group, keyed by the Organization id, and carry `organization_id`.
  - Platform-scoped events (`organization_id` is null) carry neither. They are sent only for a User Actor, because a Membership Actor cannot be resolved without an Organization.
- **Trial flag.** Every Organization-scoped event carries `is_trial`, read from the Organization when the event is sent, not when it happened. An event whose Organization no longer exists carries no `is_trial`.
  - The `organization` group gets the same value as a group property (`$group_set: {is_trial}`). Each worker process sends that `$groupidentify` the first time it sends the Organization's current value, and again only after the value changes. A failed send does not count. Its `uuid` is `uuid5(event_id, "organization")`, so a redelivery repeats it.
  - Funnels can filter on the `is_trial` event property without Group Analytics. The group property needs the Group Analytics add-on.
  - Ending a trial is not itself sent, so the group property updates with that Organization's next event.
- **Labels and privacy flags.** Every event carries `source: agentbarn-api` and `$lib: agentbarn-api`, so app events can be separated from website events. It also carries `$geoip_disable: true`.
- **Redelivery.** A redelivered event sends the same capture ids: the capture's `uuid` is the `event_id` and its timestamp is `occurred_at`. PostHog de-duplicates matching events eventually, not immediately.
- **Installation naming.** Each worker process names the Installation group once, with a `$groupidentify` in the first batch it sends successfully. It names it again only if the resolved hostname or fallback changes. Changing the URL never changes the Installation id or group key. The naming check, send, and successful update are synchronized across worker threads; captures for an already-named Installation can send concurrently. A failed or dropped send does not count, so the next batch retries the naming.
- **Failure handling.**
  - An unreachable PostHog (transport error, 408, 429 or 5xx) is retried on delivery attempts 1 and 2, then dropped with a warning on attempt 3.
  - Any other rejection dead-letters the delivery.
- **No backfill.** Events committed before the handler was attached never reach PostHog.

## Data flow

1. A business mutation commits its Domain Event together with one Event Delivery per intended handler. Most deliveries are enqueued right after commit. Telegram events raised by the shared bot itself (`blocked_bot` and `access_lost` unlinks, and `telegram.first_message.received`) are left to the outbox reconciler, so they reach PostHog within about five minutes.
2. The worker claims the `product_analytics.posthog` delivery.
3. The handler resolves the actor to a user, reads the Organization's trial flag for Organization-scoped events, and builds one `/batch/` request. The request holds the event capture, plus a `$groupidentify` naming the Installation group when this process has not named it yet, and a `$groupidentify` setting the Organization's `is_trial` when this process has not sent that value yet.
4. `PostHogClient` posts the batch to `{ANALYTICS_POSTHOG_HOST}/batch/` with a 5-second limit.

## Events

| Event | Properties beyond the common set |
| --- | --- |
| `agent.created`, `agent.deleted` | `agent_id`, `runtime` |
| `agent.started`, `agent.stopped` | `agent_id`, `runtime`, `previous_status`, `new_status` |
| `agent.updated` | `agent_id`, `changed_fields` (field names only) |
| `agent.configured` | Same as `agent.updated`, sent alongside it for every settings edit |
| `agent.paused` | `agent_id`, `runtime`; sent alongside `agent.stopped` only when a person used the Stop action (`requested` on the stop payload). Stops made to restart, update or move an Agent, idle autostop and tier-hold sweeps are not pauses |
| `agent.deployed` | `agent_id`, `connection_id`, `channel` (platform key), `runtime`; from `communication.connection.created`, once per Connection a member adds. Web Chat is not a deployment |
| `integration.connected` | Same as `agent.deployed`; only for the Organization's first Connection ever (retired ones count, Web Chat does not) |
| `subscription.cancelled` | `subscription_id`, `tier_id`, `provider`; from `organization.subscription.changed` with `change = cancel_scheduled`, an Owner cancelling in Agent Barn. Known gap: a cancellation made in Stripe's portal has a System actor and is not sent |
| `subscription.downgraded` | `subscription_id`, `tier_id` (the current Tier), `scheduled_tier_id` (the lower Tier), `provider`; from `change = downgrade_scheduled`. Same Stripe-portal gap |
| `feature.used` | `feature_name`, plus `agent_id` when the feature belongs to an Agent. `agent_memory` (`agent.memory.enabled`), `file_sync` (`agent.file_sync.enabled`), `shared_transcript` (`shared_transcript.created`), `playbook_extraction` (`playbook.extraction.requested`), `mcp_server` (`organization.mcp_server.created`) |
| `organization.member.added`, `organization.member.removed` | `membership_id`, `role` |
| `organization.role.changed` | `membership_id`, `previous_role`, `new_role` |
| `organization.ownership_transferred` | `previous_owner_membership_id`, `new_owner_membership_id` |
| `organization.created` | none (the creator is the person; for `POST /platform/users`, the Platform Administrator). A Google self-signup's trial Organization sends it as the new user. Organizations inserted by migration `d72b85f19c40`'s backfill never send it |
| `organization.updated` | `changed_fields` (`name` and/or `description`; field names only, never values) |
| `organization.deleted` | none (the Owner who deleted it is the person; sent after the Organization and its Memberships are gone) |
| `organization.llm_budget.exhausted` | `limit_usd`; the Organization's creator is the person. Sent once per budget window when spend reaches the limit; a trial's one-off credit running out is this event with `is_trial = true`. `organization.llm_budget.threshold_reached` is not sent |
| `user.onboarding.completed` | none; the user who finished is the person. Sent once, on the first `POST /onboarding/complete`. Organization-scoped to the trial the user created (so it carries `is_trial`), or platform-scoped when they created no Organization. It records that onboarding was closed, not that every step was done |
| `telegram.account.linked` | `agent_id`, `connection_id`; the Member who issued the link is the person. Sent when the shared bot spends a link token. Never the Telegram user id or username |
| `telegram.account.unlinked` | `agent_id`, `connection_id`, `reason`, in the ended link's Organization. Never the Telegram user id or username. Reasons: `user_removed` (unlinked in the web app; the Member who clicked is the person), and the following, where the Member who issued the link is the person: `relinked` (a new link replaced it), `blocked_bot` (the user blocked the shared bot, seen by the bot or by Telegram refusing a send), `access_lost` (that Member lost `agent.update` on the Agent). Known gaps: no event when a Membership deletion cascades its links away, and a link whose Connection is retired or whose Agent is deleted is not ended, so it sends none. An `access_lost` or `relinked` event whose Member is deleted before delivery is skipped as unresolvable |
| `telegram.first_message.received` | `agent_id`, `connection_id`; the Member who issued the link is the person. Sent once per link, when the shared bot first accepts a new message from the linked Telegram user for their Agent; edits and button presses do not count, and a new link has its own first message. Links made before this event existed count as already messaged. Never message content, the Telegram user id or username |
| `user.logged_in` | `method` (`password` or `google`); platform-scoped, so installation group only. A Google sign-in counts only for an existing, verified account; a Google sign-in that creates the account or enrolls an invitee is a sign-up, not a login. Failed logins, token refresh and API-key requests are not logins |
| `user.signed_up` | `method`; platform-scoped. `google` for a Google self-signup, which also sends `organization.created` for the new trial Organization (`is_trial = true`). `invite` for an invitee's first enrollment, by accepting the invitation (`POST /auth/set-password` on a user whose email is not yet verified) or by signing in with Google. Known gap: an invitee who first gets in through forgot-password never emits it |

Events in this table derived from another Domain Event (`agent.configured`, `agent.paused`, `agent.deployed`, `integration.connected`, `subscription.*`, `feature.used`) use `uuid5(event_id, <event name>)` as their `uuid`, so a redelivery repeats them. The source Domain Event is sent under its own name only where the table lists it.

The common set is `source`, `installation_id`, `installation_name`, `installation_environment`, `$groups`, `$geoip_disable`, and `$lib`. Organization-scoped events add `organization_id` and `is_trial`.

## Message counts

An hourly CronJob (`analytics-message-counts`, at minute 15) sends one `agent.messages.counted` event for each Agent, platform and direction that had messages in the previous closed hour. It sends counts only and never content.

- **Source:** `ConversationRepository.hourly_message_counts`. It buckets by `agent_chat_message.created_at`, which is when Agent Barn stored the message. That time is never changed later, so a closed hour's count is final, including late native-runtime transcripts. Messages of soft-deleted Agents are included.
- **Properties:** `agent_id`, `platform` (the Connection's platform key), `direction` (`INBOUND` from people, `OUTBOUND` from the Agent), `count`, `organization_id`, `installation_id`, both groups, `source`, `$geoip_disable` and `$lib`.
- **Person:** `distinct_id` is `installation:<Installation id>`, a pseudo-person marked `$set: {kind: "installation"}`. Exclude it from "unique users" insights by filtering on that property.
- **Ids:** `uuid` is `uuid5(Installation id, "<agent>:<platform>:<direction>:<hour>")` and `timestamp` is the hour start. A re-run of the same hour resends identical ids, which PostHog de-duplicates eventually.
- **Gating:** the CronJob exists only when the chart's `analyticsEnabled` is `"true"`. The code also sends nothing unless analytics is enabled.
- **Known gap:** a missed run loses that hour. There is no backfill.

## First runs and activation

The same CronJob, after the counts, sends activation events from `ConversationRepository.first_replies`:

- **`agent.first_run.completed`**: an Agent's first successful end-to-end run, meaning the first reply (`OUTBOUND` message) Agent Barn stored for it, on any channel including Web Chat. Sent once per Agent, in the hour that reply was stored.
- **`user.activation.completed`**: the activation criterion is that an Agent the user created has completed its first run. Sent once per user, with the first such Agent, and never again for their later Agents.
- **Person:** the Agent's creator (`created_by_user_id`). An Agent with no recorded creator sends neither event.
- **Properties:** `agent_id`, `runtime`, `channel` (the platform key of the first reply), `organization_id`, the installation properties and both groups. No `is_trial`. Never message content.
- **Ids:** `uuid` is `uuid5(Installation id, "<event>:<agent id or user id>")` and `timestamp` is when the first reply was stored.
- **Known gaps:** a missed hourly run loses those first runs for good, because the next hour sees the earlier reply. Agents and users whose first reply came before this shipped never send them.
- **Not sent:** per-message `agent.message.sent` and `agent.message.received`. `agent.messages.counted` already gives per-Agent volume by direction; one event per message would add an outbox write and a PostHog event to every message.

## Installation

An Installation is one Agent Barn database. The `installation` table holds one generated id, seeded by migration `5a1e7c3b9d20`. `InstallationRepository.get_id()` recreates the row if a restore or truncation removed it. A database cloned from another Installation carries that Installation's id.

## Project token

The default `ANALYTICS_POSTHOG_PROJECT_TOKEN` is the Agent Barn PostHog project token, committed in `api/core/config.py`. This is an approved exception to the repository rule against committing tokens. PostHog project tokens (`phc_`) are write-only and public by design: "It is ok for your project token (starts with phc_) to be public." The agentbarn.dev website ships the same token. Personal API keys (`phx_`) must never be committed.

## Privacy

Human actors are identified by UUID, never by email or full name. UUID-based tracking is pseudonymous, not fully anonymous. Deleting a user in Agent Barn does not erase their PostHog person. Names and emails sent before user-detail collection was removed remain in PostHog until separately cleaned up; this change does not delete historical data.

## Source map

| Concern | Authoritative source |
| --- | --- |
| Event Handler, allowlist, and actor resolution | `../../api/domains/analytics/event_handlers.py` |
| Installation model and repository | `../../api/domains/analytics/models.py`, `../../api/domains/analytics/repository.py` |
| PostHog batch client | `../../api/infrastructure/posthog/` |
| Configuration | `../../api/core/config.py` |
| Event subscription | `../../api/domains/events/catalog.py` |
| Tests | `../../api/tests/integration/test_product_analytics_handler.py`, `../../api/tests/integration/test_message_counts.py`, `../../api/tests/unit/test_posthog_client.py`, `../../api/tests/unit/test_config_analytics.py`, `../../api/tests/unit/test_event_handler_registry_wiring.py` |
| Delivery state | [`product-analytics/CHANGELOG.md`](product-analytics/CHANGELOG.md) |

## Change impact

Adding an event requires its name in the handler's allowlist and in the event's `handler_names`. It also needs a reviewed property list and handler tests. Adding a property requires confirming that it holds no names, display text, secrets, or user content. Changing identity, groups, or the person properties changes historical PostHog data, so record it in this document.
