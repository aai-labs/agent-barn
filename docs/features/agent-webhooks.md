# Agent Webhooks

## Read when

Read before changing Agent Webhook configuration, signed or token-authenticated machine ingress, Webhook Invocation persistence, native trigger submission, or webhook UI.

## Role in the system

An Agent Webhook lets an external system trigger one Agent over authenticated HTTP. Agent Barn owns admission, idempotency, and submission history; Hermes or OpenClaw owns the resulting one-shot Agent Trigger Job, execution history, and, when one is selected, delivery through the selected runtime-owned Communication Connection.

## Invariants

- Every Agent Webhook belongs to one Agent and carries the same Organization identity.
- Reads require Agent visibility. Editing, enabling, disabling, and retrying require Agent update; creating, rotating the credential, and retiring also require secret-management authority because they issue or destroy a signing secret or token. Invocation content requires activity-read authority.
- Every Agent Webhook has an authentication mode, `signed` (the default) or `token`, chosen when it is created and never changed; the update contract refuses `auth_mode` (422). Moving a caller to the other mode means creating a new webhook and retiring the old one. Reads return `auth_mode`. The rationale is in [the bearer-token ADR](../adr/2026-12-09-agent-webhooks-accept-a-per-webhook-bearer-token.md).
- Each webhook has exactly one credential: the signing secret in `signed` mode, the bearer token in `token` mode. Both are stored encrypted at rest in the same column and returned only when created or rotated, in `signing_secret` or `token` to match the mode; no read returns either. A token is `abwh_` followed by 256 random bits (URL-safe Base64), so secret scanners can recognise one.
- In `signed` mode public ingress verifies HMAC-SHA256 over `{X-AgentBarn-Timestamp}.{raw request body}` (Unix seconds, then a dot, then the exact bytes) before validating the versioned payload, and rejects a timestamp more than 300 seconds from the server clock. The window bounds replay of a captured request; `event_id` is still the way to make intentional caller retries safe.
- In `token` mode public ingress accepts `Authorization: Bearer <token>`, compared in constant time, with no timestamp or signature. A token is accepted only in that header, never in the URL or query string. Because nothing bounds replay in time, `event_id` is required (`400 event_id is required for this webhook`), so a verbatim replay returns the original invocation. A token holder can still send new requests until the token is rotated; rotating, disabling, or retiring stops it at once.
- There is no fallback between modes: signature headers sent to a `token` webhook, or a bearer header sent to a `signed` one, fail authentication. Every authentication failure, including an unknown, disabled, or retired webhook, returns the same `401 Webhook authentication failed`, which reveals neither the cause nor the mode.
- Ingress accepts at most 30 new invocations per webhook per 60 seconds, in either mode; above that it returns `429 Too many webhook requests` with `Retry-After: 60` and stores nothing. The count uses the webhook's invocations created in the last 60 seconds, taken under the webhook row lock. A repeated `event_id` is looked up first, so a caller's retry still gets its duplicate `202` over the limit.
- Issuing, rotating, and destroying a webhook credential records `agent_webhook.created`, `agent_webhook.rotated`, or `agent_webhook.retired` in the Security Audit in the same transaction, without the credential ([Domain Events](domain-events.md)).
- Every request must send `X-AgentBarn-Webhook-Version: 1`. After authentication, a missing or unsupported value is rejected with 400 naming the header (`Missing X-AgentBarn-Webhook-Version header. Send X-AgentBarn-Webhook-Version: 1.`), before an invocation is stored.
- The payload requires only `prompt`, capped at 5,000 characters at ingress to match the Hermes job prompt limit; longer prompts are rejected with 400 before an invocation is stored. When the caller supplies `event_id` (optional in `signed` mode, required in `token` mode), `(webhook_id, external_event_id)` identifies one Webhook Invocation and caller retries return it without resubmitting. Without `event_id`, every accepted request creates a new invocation.
- An Agent Webhook either selects one enabled runtime-owned Slack, Discord, Telegram, or Teams Connection that has a default channel (Slack `default_delivery_target`; otherwise `home_channel_id`), or has `delivery_platform` `null`, "No channel post". Create requires an explicit choice; on update an explicit `null` switches to No channel post and an omitted field leaves delivery unchanged. Eligibility is checked when listing platforms, on create and update, and again before each dispatch, only when a platform is selected; an invocation whose Connection lost its default channel fails with `DELIVERY_CHANNEL_UNAVAILABLE`. The runtime delivers to that default channel; selecting an individual channel is deferred.
- With No channel post, the listener creates the native job with delivery switched off (Hermes `deliver: "local"`; OpenClaw `--no-deliver`), so nothing is posted to chat and the Agent acts and replies only through its own tools, such as its Jira integration. A listener older than this contract refuses a `null` platform with `400 invalid trigger`, recorded as `DISPATCH_FAILED` / `AGENT_REJECTED_TRIGGER`; the Agent must be updated first.
- A Webhook Invocation records only trigger submission: `RECEIVED`, `SUBMITTED`, or `DISPATCH_FAILED`. It stores no Agent output and receives no execution callback.
- The product API makes at most three bounded transport attempts per dispatch generation. Every attempt uses the same idempotency key.
- A UI retry is allowed from `DISPATCH_FAILED`, or from `RECEIVED` once it has not changed for two minutes (longer than a whole dispatch, so the API process that owned it is gone). The webhook must be enabled. A retry increments the dispatch generation and resubmits the same invocation; a result from a superseded generation is discarded.
- `202 Accepted` from the private Agent listener means the native scheduler durably accepted the one-shot job. It does not mean execution or provider delivery succeeded.
- Retiring a webhook closes public ingress and destroys its signing secret or token. It does not cancel Agent Trigger Jobs already accepted by a runtime.
- Webhook triggers never create Communication Deliveries and never pass through the Communications Gateway or Platform Plugin registry.

Eligibility follows the [fixed Platform ownership contract](../architecture/runtime-and-deployment.md#platform-plugin-boundary), independent of the legacy deployment allowlist.

## State model

```text
RECEIVED ── native scheduler accepts ──> SUBMITTED
    │
    ├── submission cannot be accepted ─> DISPATCH_FAILED
    │                                      │
    │                                      └── explicit retry ─> RECEIVED
    │
    └── stalled for two minutes (API process died mid-dispatch) ── explicit retry ─> RECEIVED
```

`SUBMITTED` is terminal in Agent Barn. Hermes/OpenClaw runtime history is authoritative after that boundary.

## Primary flow

1. An authorized user creates an Agent Webhook, chooses its authentication mode, selects an eligible runtime-owned platform or No channel post, and copies the one-time signing secret or token.
2. An external system posts a versioned JSON body to the public URL. In `signed` mode it puts the current Unix time in `X-AgentBarn-Timestamp` and signs the timestamp and raw bytes; in `token` mode it sends the token as `Authorization: Bearer <token>` and a unique `event_id`.
3. Agent Barn authenticates the request and, under the webhook row lock, finds the existing invocation when the caller supplied a repeated `event_id`, refuses the request when the webhook is over its rate limit, or creates the invocation.
4. For a new invocation, Agent Barn immediately calls the Agent's authenticated private trigger listener, retrying transient submission failures at most three times.
5. The listener deduplicates by `invocation_id:dispatch_generation` and creates, or finds, a deterministically named native one-shot job scheduled a few seconds ahead. The native scheduler fires it; the listener never force-runs a job, so a found job is never triggered twice. Submission is at most once: a pending receipt is committed before the create call, and a retry that finds it pending with no job by that name returns a non-retryable `409` ("outcome unknown") rather than recreating a job that may already have run and deleted itself. When the failure proves nothing was created (the runtime refused the connection, the OpenClaw CLI is missing, or the runtime returned 4xx), the listener drops the pending receipt so the same key can submit again. Runtime 4xx rejections are returned as non-retryable, and the listener's reason is recorded as the invocation error.
6. Agent Barn records `SUBMITTED` plus the native job identifier, or `DISPATCH_FAILED` plus a safe submission error. It does not poll or receive a completion callback.
7. Hermes/OpenClaw executes the job in an isolated session and natively posts the final result to the selected platform's configured default channel. With No channel post it posts nothing; the Agent's own tools carry any reply.

## Source map

| Concern | Authoritative source |
|---|---|
| Persistence and DTOs | `../../api/domains/agent_webhooks/models.py` |
| Tenant-aware persistence and idempotency | `../../api/domains/agent_webhooks/repository.py` |
| Authorization, signature and token checks, and orchestration | `../../api/domains/agent_webhooks/service.py` |
| Credential Security Audit events | `../../api/domains/events/catalog.py`, `../../api/domains/events/security_audit.py` |
| Bounded product-to-Agent dispatch | `../../api/domains/agent_webhooks/dispatch.py` |
| Product and public HTTP contracts | `../../api/domains/agent_webhooks/routes.py` |
| Native Hermes/OpenClaw job admission | `../../api/domains/agents/scripts/agent-trigger-server.py` |
| Runtime packaging and private Service (local: `make forward-triggers AGENT=<id>`) | `../../api/domains/agents/builders/`, `../../api/domains/agents/scripts/hermes/start.sh`, `../../api/domains/agents/scripts/openclaw/start.sh` |
| UI schemas, hooks, and components | `../../web/src/features/agent-webhooks/` |
| Schema migrations | `../../api/migrations/versions/7a9c2e4f6b81_add_agent_webhooks_and_invocations.py`, `../../api/migrations/versions/95f22af4c8b3_agent_webhook_auth_mode.py` (authentication mode; its downgrade refuses while `token` rows exist), `../../api/migrations/versions/674049c8fbbd_agent_webhook_optional_delivery.py` (nullable delivery platform; its downgrade refuses while No channel post rows exist) |
| Backend coverage | `../../api/tests/integration/test_agent_webhooks.py`, `../../api/tests/integration/test_agent_webhook_migrations.py`, `../../api/tests/unit/test_agent_trigger_server.py` |
| Runtime contracts for No channel post | `../../api/runtime_tests/webhook_delivery_contract.py`, `../../api/runtime_tests/test_hermes_webhook_delivery.py`, `../../api/runtime_tests/test_openclaw_webhook_delivery.py` |
| UI coverage | `../../web/tests/e2e/agent-webhooks.spec.ts`, `../../web/tests/pages/agent-webhooks-page.po.ts`, `../../web/tests/pages/data-support/agent-webhook-data-support.po.ts` |

## Change impact

Changing admission, authentication modes, the rate limit, invocation identity, status, or retry behavior requires API contract and migrated-PostgreSQL coverage. Changing how a mode authenticates also changes the UI's reveal examples and payload hints, and weakening either mode's replay bound needs a new ADR. Changing native job submission affects the private listener, both runtime builders and startup scripts, the Agent Service port, and runtime contract tests. Changing eligible delivery platforms affects Connection validation and the webhook-specific UI selector, but must not introduce a Communication Delivery or provider sender into this flow. Changing what a `null` platform means affects the listener's payload validation, both runtimes' native job flags (pinned in the runtime contract tests), and the Hermes startup audit, which skips `agentbarn-hook-*` jobs with `deliver: local`. The listener ships in the runtime ConfigMap, so a listener change marks every Agent "update available". Every Webhook Invocation row is a Request in the Organization activity read ([`business-value.md`](business-value.md#organization-activity)). Changing admission, deduplication, or when a row is created therefore changes that count. So would writing a Conversation Message for an invocation, which would count it twice.
