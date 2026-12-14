# Agent Webhooks decoupling delivery state

Related context: [`../agent-webhooks.md`](../agent-webhooks.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../../guidelines/epics.md`](../../guidelines/epics.md)

## Current state

- Delivered: independent Agent Webhook configuration and signed or bearer-token ingress, idempotent Webhook Invocations, direct native Agent Trigger Job submission for Hermes/OpenClaw with a native channel post or none, bounded submission retries, explicit failed-submission retry, and the webhook-specific UI.
- Removed: the unreleased Communications-backed webhook Platform, event-specific Communication Delivery behavior, and their tests and UI filtering. See the [Communications change log](../communications/CHANGELOG.md).
- Preserved: Web Chat/Email gateway behavior and the shared runtime protocol remain supported. The adapter uses version 2; version 1 and staging-only version 3 remain accepted for existing consumers. Native chat follows the [fixed transport contract](../../architecture/runtime-and-deployment.md#platform-plugin-boundary).
- Next: per-webhook channel selection stays deferred.
- Blockers: none.

## Slice history

### 2026-09-22 — Independent Agent Webhooks foundation

- Delivered Agent Webhook CRUD, one-time secret reveal and rotation, signed `/agent-hooks/v1/{webhook_id}` ingress, caller idempotency, invocation history, tenant constraints, and focused integration coverage.
- Added migration `7a9c2e4f6b81`.

### 2026-09-22 — Native trigger submission and UI cutover

- Replaced the rejected claim/lease/polling design with immediate product-to-Agent dispatch.
- Added the `RECEIVED`, `SUBMITTED`, and `DISPATCH_FAILED` submission model. Agent Barn stores neither Agent output nor native execution/delivery state.
- Added an authenticated private listener to both runtime images. It deduplicates each dispatch generation, creates a native one-shot Hermes/OpenClaw job, and acknowledges only after scheduler acceptance.
- Added selection of an enabled native Slack, Discord, Telegram, or Teams Connection. Final output goes through that runtime's configured default channel; per-webhook channel selection remains deferred.
- Added webhook-specific UI schemas, hooks, CRUD, one-time secret reveal, invocation history, and retry for `DISPATCH_FAILED` only. The UI no longer imports Communication Connection webhook/call contracts.
- Collapsed the unreleased webhook migrations into `7a9c2e4f6b81`; no released migration was rewritten.
- Made `event_id` optional: only `prompt` is required, and caller idempotency applies only when `event_id` is supplied.
- The listener now schedules the native one-shot a few seconds ahead instead of creating it a year out and force-running it. A forced OpenClaw run keeps the future schedule, which would have fired the job again later. Runtime 4xx rejections no longer consume transport retries.
- Added Playwright coverage for the one-time secret reveal, prompt-only example, and failed-submission retry; associated the reveal and detail labels with their inputs.
- Added `make forward-triggers` and local `AGENT_TRIGGER_URL` overrides so host and Compose APIs reach the k3d Agent listener on port 8082.
- Capped `prompt` at 5,000 characters at ingress (the Hermes job prompt limit) and stated the cap in the UI payload hint.
- Delivery platforms now require a default channel (Slack `default_delivery_target`, otherwise `home_channel_id`). This is checked when listing platforms, on create and update, and before each dispatch (`DELIVERY_CHANNEL_UNAVAILABLE`).
- Made listener submission at-most-once. A pending receipt is committed before the create call. On a retry where no job by that name exists, the listener returns `409` instead of recreating a job that may already have run. The listener's rejection reason is recorded on the invocation.
- Retired the webhook Communication Platform in migration `b6d4f0a91c37`, deleting its Connections and their deliveries, journal entries, and transcript rows.

### 2026-09-22 — Review hardening

- Ingress now runs dispatch in the threadpool instead of blocking the API event loop for up to the full dispatch retry budget.
- The signature now covers `X-AgentBarn-Timestamp`, and requests outside a 300-second window are rejected to bound replay. Contract version stays `1` because it has not been released.
- `RECEIVED` invocations that have not changed for two minutes can be retried, so an API crash mid-dispatch no longer strands them. Retry requires the webhook to be enabled.
- The listener drops its pending receipt when a create provably made no job, so the API's in-dispatch retries can succeed instead of ending in "outcome unknown".
- The UI gates create, rotate, and remove on `agent.secret.manage`, and reports mutation failures instead of leaving unhandled rejections.

### 2026-09-23 — Public ingress route

- The API ingress now routes `/agent-hooks/v1` to the API. It previously exposed only `/api` and `/communications/v1/webhooks`, so external callers got Traefik's `404 page not found`.

### 2026-12-09 — No channel post

- `delivery_platform` is now nullable: `null` is "No channel post", for an Agent that acts and replies through its own tools (for example a Jira comment). Create still requires an explicit choice; an explicit `null` on update switches to it. The Connection eligibility check runs only when a platform is selected.
- Dispatch sends `delivery_platform: null`. The listener creates the Hermes job with `deliver: "local"` and the OpenClaw job with `--no-deliver` instead of `--announce --channel`; runtime contract tests pin both against the runtime images. The listener change marks Agents "update available"; an Agent on the old listener refuses the dispatch with `AGENT_REJECTED_TRIGGER` until it is updated.
- The Hermes startup audit no longer reports `agentbarn-hook-*` one-shots with `local` delivery, which is intended, as needing repair. Webhook one-shots that post to a channel are still audited.
- The UI offers "None: the Agent replies through its own tools" on create and edit, selects it when no eligible Connection exists instead of blocking creation, and says the Agent must be up to date first.
- Added migration `674049c8fbbd`. Existing webhooks keep their platform. Its downgrade refuses while No channel post webhooks exist, active or retired; retire and delete them first.

### 2026-12-09 — Bearer-token authentication

- Added a per-webhook authentication mode, `signed` (default, unchanged) or `token`, fixed at creation. Token mode accepts `Authorization: Bearer <token>`, compared in constant time, so callers that cannot compute an HMAC, such as Jira Automation's "Send web request", can trigger an Agent. Token-mode requests must carry `event_id`. See the [ADR](../../adr/2026-12-09-agent-webhooks-accept-a-per-webhook-bearer-token.md).
- Tokens are `abwh_` plus 256 random bits, stored encrypted in the existing credential column, and issued, shown once, rotated and destroyed like the signing secret under the same permissions.
- Ingress now refuses more than 30 new invocations per webhook per minute with `429` and `Retry-After: 60`, in both modes. A repeated `event_id` still returns its duplicate.
- Webhook credential issue, rotation and retirement are recorded in the Security Audit as `agent_webhook.created`, `.rotated` and `.retired`, in both modes.
- The UI offers the authentication choice on create, reveals the token once with a bearer `curl` example, and words rotation per mode.
- A missing or unsupported `X-AgentBarn-Webhook-Version` is now rejected with a 400 that names the header, instead of `Unsupported webhook contract version ''`. A real Jira Automation rule hit this when the header was left out.
- Added migration `95f22af4c8b3`. Existing webhooks become `signed`. Its downgrade refuses while token-mode webhooks exist, active or retired; retire and delete them first.
