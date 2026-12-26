# Costs

## Read when

Read before changing spend attribution, the cost sync job, cost healing, cost summaries, monthly aggregates, deleted-agent handling, cost status labels, or any Costs UI: the Organization and platform Costs pages or an Agent's Costs tab.

## Role in the system

Costs owns a persistent record of every billed LLM call. A periodic job pulls LiteLLM's spend log into the `cost_record` table, attributes each row to an agent and organization, and recovers costs LiteLLM failed to record by asking OpenRouter what it actually charged. The Agent, org and platform read surfaces query that table, never LiteLLM.

Reading the proxy at request time — the earlier arrangement — meant a failed query rendered as a confident $0.00, corrected figures had nowhere to live, and server-side filtering and pagination were impossible.

## Invariants

### Storage

- `cost_record` is the source of truth for both read surfaces. Nothing reads LiteLLM at request time.
- Identity columns (`agent_id`, `organization_id`) carry no foreign keys. Cost history is financial record-keeping and stays queryable after the agent or organization is deleted; the display names are captured at write time rather than joined at read time.
- `spend` is `NUMERIC(20,12)` and is never rounded at ingest. Exactness decides whether a row still needs healing. Read models expose it as a float, which only has to be legible.
- Only an allowlist of LiteLLM spend-log fields is stored. Message content, request payloads, caller IP, request tags, end user and session id are deliberately not (see `../adr/2026-07-30-platform-oversight-without-organization-access.md`).
- Rows are unique on `request_id`.

### Sync

- The watermark is derived from `max(occurred_at)`, not stored, and is rewound by an hour on each run because rows land in the spend log after the call they describe. An empty table yields the epoch, which *is* the backfill — there is no first-run special case.
- Spend logs are read in **ascending** time order. Under LiteLLM's default `desc`, a truncated run would store only the newest rows, push the watermark to now, and skip all older history permanently.
- A failed page stops the run rather than skipping it. Pages are ascending, so the watermark already covers everything written and the next run resumes exactly there; skipping ahead would leave a hole nothing revisits.
- Attribution is built from our own `agent` table, keyed by the SHA-256 of each decrypted LiteLLM key. LiteLLM cannot answer it: on production's 40,674 rows its own `agent_id` is NULL on every one and `organization_id` is an empty string on every one. Soft-deleted agents are included, because their keys still appear in historical logs.
- The upsert is guarded on `source = 'litellm_live'`. Each run re-reads the last hour and LiteLLM still reports zero for an already-healed row; an unguarded upsert would revert the recovered figure, re-queue the row, and repeat every 15 minutes without converging.
- Display names are merged with `COALESCE`, never replaced. A later sync can legitimately fail to resolve a hard-deleted agent, and overwriting would erase the only record of who spent the money.

### Healing

- A heal candidate is a successful call with tokens, zero spend, `source = 'litellm_live'`, and an OpenRouter generation id. The predicate matches the partial index exactly.
- The generation-id test is what separates "we lost the cost" from "there was no cost". Failed calls record a UUID request id; treating one as healable would give a failed request fabricated spend.
- Any successful OpenRouter lookup marks the row healed, **including one reporting zero**. A genuinely free generation is still an answer; leaving it untagged would have every future run fetch it again.
- A 404 leaves the row alone. It means "we could not find out", not "this call was free", and writing a zero would assert the latter.
- Healing is unbounded and self-resuming: healed rows stop matching the predicate, so there is no cursor. Only the max-runtime guard bounds a run. Rows are read in batches for memory, and the run loops until the backlog is drained.
- A row a 404 left alone stays a candidate for ever, so the same query keeps returning it. A run therefore remembers what it has already attempted and stops once a batch holds nothing new — otherwise an unresolvable remainder would spend the whole runtime budget re-reading itself every fifteen minutes.

### Reads

- Every aggregate and the row list run through the same predicate, so a stat card and the table beneath it cannot describe different sets of calls.
- The ranked Agent table is not capped, unlike the per-Agent series behind the chart: a line per Agent stops being readable after a handful, but a table has to account for every Agent that spent anything. It keeps the unattributed bucket for the same reason the Organization ranking does.
- On the org surface `organization_id` is pinned by the route and never read from the query string.
- On the Agent surface (`/costs/agents/{agent_id}`, `/calls`, `/monthly`, `/filters/models`) both `organization_id` and `agent_id` are pinned from the authorized Agent. Its filter dependency has no agent dimension, so a query-string `agent_id` cannot re-point the read. The summary, the call list and the model options share one filter (model, search), so the Agent's cards and its call table count the same calls.
- Monthly aggregates are whole UTC calendar months, oldest first, ending with the month in progress. Their span is a month count (`months`, 1–24, default 12), not the page's date range: a range picked for the charts would cut through the first and last month. Every other filter dimension still applies. Quiet months are returned as zero, like empty series buckets. The UI drops the months before the first one with any calls: those mean "no history yet", not "spent nothing", and averaging them would divide a new Agent's spend by months it did not exist for. Quiet months after the first call stay in the table and the average.
- Only the month in progress carries `projected_spend`: month-to-date spend extrapolated linearly over the whole month. The UI compares that month with the previous one on its projection, because month-to-date against a whole month would read as a fall every month until its last day.
- A projection needs a day of the month behind it (`MIN_ELAPSED_FOR_PROJECTION_SECONDS`) and is `null` before that. The extrapolation divides by elapsed time, so half an hour into the 1st a few cents reads as tens of dollars — and that figure would drive "on pace for" and the month-over-month change. Below the floor the month reports its spend so far and no projection.
- The UI's "last month" figure is read from the same history slice as the average, so an Agent whose first call is this month is offered no previous month rather than a $0 one. A $0 month inside the slice is real and still shown.
- The platform surface has its own routes, service and read model. The org surface must have no code path that can return another organization's name or spend.
- The unattributed bucket stays inside platform totals and is also reported separately. Excluding it would make the platform total exceed the sum of the organizations listed beneath it.
- The OpenRouter balance is reported as one of three states, never as a bare number: `ok` carries the key's remaining credit and its limit, `no_limit` means the key spends without a ceiling, and `unavailable` means the poll failed. The last two used to collapse into a single null, which let "we cannot read it" render the same as "there is nothing to worry about".
- The balance, cost healing and the `agentbarn_openrouter_credits_remaining` metric use the OpenRouter key a Platform Administrator saved in Platform Admin settings, or `OPENROUTER_API_KEY` while none is saved.
- The platform surface warns when a healthy read falls below $5, the threshold the `OpenRouterCreditsLow` alert uses, so the page and the pager cannot disagree. An `unavailable` read warns separately, matching `OpenRouterCreditsUnknown`.
- Both Costs pages refetch on a one-minute timer (`costsPollingOptions`), so spend and the OpenRouter balance stay current on a page left open. The filter dropdown options are left out: their contents only change when a new Agent or model appears, and a stale list costs the reader nothing. The Refresh button stays, for a reader who does not want to wait out the interval.
- A hidden tab issues no requests, but the timer behind it keeps running and only skips the fetch. That is why the polled queries set `refetchOnWindowFocus` against the global default: without it a tab brought back after an hour would show hour-old spend until the next tick, up to a minute later.
- The two record lists are infinite queries, so each tick refetches every page the reader has loaded, not just the first. Twenty pages of scrolling means twenty requests a minute. The Refresh button already behaved this way, so polling adds no new shape of load, and `maxPages` is deliberately unset: capping it would drop pages the reader had already scrolled past.

### Authorization and status

- Per-Agent LiteLLM keys are encrypted at rest. A key allocated for a failed, unowned Agent create is deleted; if deletion fails, the key is blocked as a safety fallback.
- Deleting an Agent blocks its LiteLLM key rather than deleting it, preserving key identity and therefore historical attribution.
- Organization cost summaries require the Organization Permission `cost.read`; fixed Organization Owner/Admin roles receive it. An Agent Access Role never authorizes an Organization-wide summary.
- Per-Agent detail requires `cost.read` through the effective Agent Access Role. Agent Viewer, Editor and Owner can read accessible active-Agent costs; Organization Owner/Admin may also read deleted-Agent history.
- Per-Agent detail respects the requested window. It previously read `/key/info`, which is lifetime spend and ignores the date range.
- Every Agent-surface read, including its calls, monthly totals and model options, authorizes through `_authorized_agent` with the same Agent Access and deleted-Agent rules as the detail read. None of them requires the Organization-wide `cost.read`.
- The Agents overview totals spend for a page of Agents through `CostService.spend_for_agents`: the caller's Agent-level `cost.read` scope joined to the Agent, over the same predicates as the Costs tab, so a row and its cost panel agree. An Agent the caller cannot read is absent from the result, and no Organization total is produced (see [`resource-usage.md`](resource-usage.md)).
- The Agent's Costs tab is gated on `cost.read` alone and does not require `activity.read`, unlike the Activity tab (see [`agent-activity.md`](agent-activity.md)). A custom Agent Access Role can grant one Permission without the other, and Costs is the only surface that makes a Permission-`cost.read`-but-not-`activity.read` reader's access reachable.
- Per-Agent detail carries its own spend trend, prompt-size trend and cost-per-call histogram, plus call, failure, recovered-call, latency and burn-rate figures. They are built from the same queries the Organization summary uses under an Agent-pinned filter. It is not read from the summary: that surface requires the Organization-wide `cost.read` an Agent Access Role never grants, so an Agent Viewer or Editor could not load it. The response echoes the resolved window and granularity, because a chart cannot label a bucket without knowing the resolution it was grouped at.
- Failed calls are counted in `total_calls` and in every average that divides by it, including `avg_cost_per_call` and `avg_prompt_tokens`. That is the basis the Organization summary already uses, so a per-Agent average and an Organization one describe the same thing and can be read against each other. `failed_calls` is reported alongside them because a run of failures is worth seeing on its own, not because it is excluded.
- Cost-facing status is mapped to `active`, `stopped`, `error` or `deleted`; it is not the persisted AgentStatus enum.
- Every platform route requires `require_platform_admin`. Nothing re-scopes by membership, because a platform admin deliberately has none.

## Playbook Extraction attribution

A [Playbook Extraction](playbooks.md#model-and-billing) calls models with its source Agent's own LiteLLM key, so its spend is attributed to that Agent like the Agent's own calls, shows on its Costs tab, and counts against its Agent and Organization budgets. No separate key, marker, or bucket exists; the run also records its own token usage and LiteLLM-reported cost.

## Template Check attribution

[Template Checks](templates-and-skills.md#template-checks) use LiteLLM keys of their own, which belong to no Agent. An Organization's key is on its team, so its checks, including those of an Agent's Override Draft, count against the Organization's AI budget and not the Agent's. Cost sync recognizes the key by its hash and records the call with the Organization, `agent_id=NULL` and the display name `Template checks`. The ranked Agent table lists calls without an Agent by that name, so checks and Agent Memory each have a row. The platform's own key belongs to no Organization, so its spend is in the platform's unattributed totals. Each check also records its own LiteLLM-reported cost.

## Agent Memory attribution

Hindsight's trace API has token counts but no billed amount or provider generation
ID. We therefore do not ingest or price its traces. The pinned Hindsight startup
bridge carries the canonical `org-<uuid>` bank from its operation ContextVar into
the OpenAI-compatible request's `user` field. LiteLLM stores that as `end_user` in
its spend log, including background retain/consolidation calls. Calls outside a
bank context are permitted only during explicit server connection verification
and remain platform costs. Other bankless calls fail before model execution.

Cost sync recognizes this marker only on `MEMORY_LITELLM_KEY_HASHES`, the allowlist
of dedicated Hindsight bootstrap key hashes or registered Organization memory keys.
Registered keys identify their Organization directly; request bank markers cannot
change that identity. Shared legacy keys still require the canonical bank marker. A forged bank marker on an Agent key
cannot change attribution. Invalid, noncanonical, or unknown bank markers remain
in platform unattributed totals. No arbitrary end-user value, trace, prompt,
response, or metadata is copied into `cost_record`.

Memory rows have `is_memory=true`, their Organization identity and captured name,
`agent_id=NULL`, and the display name `Agent Memory`. They count in Organization
and platform totals, without appearing in any Agent's Costs tab or active-Agent
count. They use the same request ID, exact spend, replay guard, and OpenRouter
healing as all other LiteLLM rows, so each model call is counted once.
Migration `e4c9b72a6f10` defaults existing rows to `is_memory=false`.

The deployment bridge is pinned to Hindsight 0.10.2's OpenAI-compatible provider;
its concurrent-bank contract exercises real HTTP requests for retain, reflect,
background consolidation, and startup verification. Changing the provider/image
requires checking this contract. Key rotation and local setup belong in
[operations](../guidelines/operations.md#agent-memory-deployment).

## Organization LLM budgets

Organization and Agent spend limits share the Organization's renewal window:

| Limit | Set by | Stored on | Enforced on |
| --- | --- | --- | --- |
| Spend Ceiling | Platform Administrator | `organization.llm_budget_usd` (never NULL) | — |
| The Organization's own limit | Owners and Admins (`llm_budget.manage`) | `organization.llm_own_budget_usd` (NULL follows the ceiling) | The Organization's team: `own ?? ceiling` |
| Default Agent limit | Owners and Admins | `organization_agent_settings.default_agent_llm_budget_usd` (NULL follows `AGENT_DEFAULT_LLM_BUDGET_USD`) | — |
| An Agent's own limit | Owners and Admins | `agent.llm_budget_usd` (NULL follows the default) | The Agent's key: `min(own ?? default, Organization limit)` |

### Agent Memory spend gate

The optional [Agent Memory](agent-memory.md) backend resolves one encrypted
LiteLLM virtual key per Organization, attached to the same team as its runtime
keys. Retain, reflect, and queued consolidation therefore share the team's
native spend cutoff with runtime calls. Memory keys are backend-only, allow the
platform's configured models, and have no per-Agent budget: shared consolidation
can combine multiple Agents' contributions.

For historical calls made using the shared bootstrap key, the Organization's
remaining team allowance is reduced by that key's imported memory charges in the
current renewal window. Only configured legacy key hashes are added to the team
snapshot; new team memory charges already count there. Budget views and threshold
alerts use this combined total. Reconciliation refreshes the reduced allowance as
late legacy charges arrive. Migration `f69a2e0c847d` adds encrypted credentials and
a partial `(organization_id, occurred_at)` index restricted to memory charges.

Before forwarding retain or reflect, the gateway also checks observed spend.
A zero limit blocks immediately; positive limits need a runtime snapshot at most
10 minutes old, a cost-sync heartbeat at most 20 minutes old, and a future renewal
(a one-off limit has none and needs none).
Missing or invalid accounting returns 503, and observed exhaustion returns 429.
Recall remains available. Migration `f2a8d41b9c63` adds the sync heartbeat, updated
only after a complete paging pass, independently of OpenRouter healing.

LiteLLM enforcement uses observed billing, not reservations. Concurrent calls,
late billing and healing can overshoot; accepted jobs are not cancelled. Queued
jobs still encounter the same team cutoff when they make their model calls.
Historical shared-key charges affect the cap after import and reconciliation. The reconciler runs every 15 minutes: rollout
can retain the old runtime allowance until that pass, and renewal can retain a
legacy-reduced allowance until the next pass. Run reconciliation during rollout
with `make reconcile-llm-budgets` before accepting model traffic when legacy
shared-key spend exists (see [budget operations](../guidelines/operations.md#organization-llm-budgets)).
Calls made through an operator-run bridge without platform settings continue to
use the bootstrap key and do not receive the shared-team guarantee.

### Runtime limit management

`../../api/domains/organizations/llm_budget_service.py` owns the ceiling and the
Organization's own limit; `../../api/domains/agents/llm_budget.py` owns Agent limits;
`../../api/domains/agent_settings/service.py` owns the default Agent limit;
`../../api/infrastructure/litellm/client.py` owns the remote team/key API calls.

**Nobody is uncapped.** A new Organization starts at
`ORGANIZATION_DEFAULT_LLM_BUDGET_USD` whichever path creates it. The migration that
introduced these limits gave every existing Organization without a ceiling $10,000 a
month, and every existing Organization its ceiling as its default Agent limit, so
existing Organizations and their Agents keep behaving as before until a limit is
changed. The ceiling still does work there: LiteLLM counts a budget's first window
from all the spend a key or team has ever had and only zeroes it when the window
renews, so giving every team a window now means a real limit set later is measured
against that month's spend. Keys are zeroed by the API the first time they are capped
(see the rollout note in `docs/guidelines/operations.md`). The ceiling can be changed
but never cleared; "no practical limit" is a very large amount. A new Agent's key is
issued with its limit already on it.

**Lower limits never exceed higher ones.** Asking for an Organization limit above the
ceiling, or an Agent or default Agent limit above the Organization's, is refused
(`400`) rather than silently stored as something else. Lowering a limit instead pulls
everything beneath it down with it: a lower ceiling lowers the Organization's own
limit, and a lower Organization limit lowers the default and every Agent limit above
it. Each of those is recorded as its own change Event whose `reason` says it followed
from another change. The sum of Agent limits may exceed the Organization's; the
team budget still binds.

**One window.** Windows are restricted to `1d`, `7d` and `30d` because LiteLLM snaps
those to calendar boundaries — next midnight, next Monday, the 1st of the month — no
matter when a budget was set. The team and every Agent key therefore renew at the
same moment; any other `Nd` would renew N days after it was set and drift. `30d` is a
calendar month, not a 30-day interval.

**Limits on Credit.** An Organization on a one-off limit runs on Credit (see
[Credit](credit.md)): any limit beneath its ceiling would be a lifetime cap that no
top-up could lift, so its own limit, Agent limits and the default Agent limit are refused,
any left from before is ignored and not shown, and every Agent key carries the
Organization's limit.

**One-off limits.** A Trial Organization's limit is its Trial Credit, granted once:
its window is stored as `once`, which the LiteLLM client sends as no
`budget_duration`, so the team and every Agent key accumulate spend for good and never
renew (proven against the pinned image by
`../../api/tests/integration/test_one_off_spend_limit_litellm_contract.py`). A key that
never had a window is normally zeroed before its first cap; a one-off key is not, since
its spend is the credit already used. The Agent Memory spend gate counts memory spend
since the Organization was created. `once` is never offered as a window to choose: a
Platform Administrator who changes only a trial's amount keeps it one-off, and choosing
a renewing window moves the trial onto it. When the credit runs out the Agent stops,
exactly as at any other limit. Moving onto a renewing window keeps the spend already used:
the pinned LiteLLM cannot zero a team's spend, so a key that had a limit keeps its spend too
(only a key that never had a limit or a window is zeroed before its first cap). Team and
keys then reset together at their first renewal.

When LiteLLM is configured, every Organization receives a LiteLLM team whose
`team_id` is the Organization UUID. Creating an Organization, through either path that
does, pushes its team with the limit already on it. A remote failure is logged
without undoing the committed Organization; first Agent key creation provisions the
team again — with the Organization's limit, so it is never uncapped in between — and
fails rather than issuing an unassigned key. `ensure_team_exists` never writes policy
over an existing team: issuing a key must not re-assert a policy its caller was not
given. The internal memory-key provisioning service does apply the stored
Organization policy before issuing a key, so the shared team cap is already in
force.

Rows are authoritative and LiteLLM is a projection of them. A limit is stored with
its change Event first and pushed second, so a proxy failure surfaces as `502` with
the setting retained. Only changed fields are written, because re-sending a window
reschedules the renewal date. When an Organization-wide change moves many Agents,
only the keys whose resolved limit actually changed are rewritten; a key that cannot
be updated is left to reconciliation rather than failing a change already saved. The
reconciliation job pushes every team and every Agent key, and also re-applies the
"never above the Organization" rule, so an Agent limit left above a lowered
Organization limit by an interrupted request is brought back within it. It then sets
every live Agent key's model list ([LLM Providers](llm-providers.md#provider-access)).

Keys issued before an Organization had a team carry none, so the team budget does not
bind them until they are enrolled — `enroll_llm_keys` attaches them and refuses to move
a key that already belongs to a different team. A Platform Administrator sees which
Agents are not covered, by name, beside the ceiling controls.

Owners and Admins manage every level beneath the ceiling in one place, Settings →
Spend limits: the Organization's own limit, the default Agent limit, and a table of
each Agent's limit and where it comes from (`GET
/organizations/{id}/agents/llm-budgets`, Organization-wide `cost.read`). Lowering the
Organization's limit shows what it will pull down before it is saved. The Costs page
shows spend against the limit read-only, and each Agent's own limit is also set from
that Agent's configuration.

Threshold alerts cover both levels. The Organization's go to its Owners and Admins, and
to Platform Administrators when it is exhausted. An Agent's go to its creator and
Owners — the same people told about its lifecycle — and never to Platform
Administrators, since one Agent running out is its Organization's business. An
Organization's exhausted alert (`organization.llm_budget.exhausted`) also goes to
product analytics, attributed to the Organization's creator; see
[`product-analytics.md`](product-analytics.md).

LiteLLM enforces its own recorded spend, independently of `cost_record` and
OpenRouter cost healing. That figure is known to sit slightly below the truth —
healing recovers costs LiteLLM booked as zero, into our table only, and cannot write
them back — so a cap binds marginally late in real dollars and always fails open,
never closed. Historical requests made before team attachment are not retroactively
charged. In-flight requests can exceed any cap. This is a proxy spend cutoff, not an
exact provider-invoice ceiling, and only calls using enrolled LiteLLM runtime or Organization memory keys count.
A rejection does not stop the Agent container or suspend the Organization; model
calls fail until the limit renews or is raised. Both runtimes' in-pod LLM proxy
catches the rejection before the runtime sees it — matched on the error body, since
the proxy has answered with `400`, `429`, and `422` on releases after the pinned one,
and those statuses also carry malformed requests and ordinary rate limits that must
keep their own errors. It never passes the `429` on, because both runtimes retry a
`429` as a rate limit indefinitely and the person chatting would never hear back.

Neither runtime carries an error reason out faithfully: OpenClaw replaces any `402`
with its own "top up your API key" billing text, and Hermes aborts the turn. So a
refused **chat completion** is answered as an ordinary assistant reply whose text is
the notice "A model spend limit has been reached, so this agent cannot reply right
now…", in the request's own format (JSON, or a server-sent event stream when
`stream` is true). Native Slack, Telegram, Discord and Teams post it like any other
reply, including from scheduled runs. Any other refused endpoint, or a request the
proxy cannot read back, still gets a terminal `402` with the same message.

The proxy also records the refusal in the container
([model proxy notices](../architecture/runtime-and-deployment.md#model-proxy-notices)). The
Communications adapter in the same container reports a Web Chat or Email turn that ended
with the notice, or that the runtime failed after the refusal, as `SPEND_LIMIT_REACHED`, and
does not post the notice as an Agent reply. A turn that recovered and ended with another
reply succeeds. A [Workflow step](agent-workflows.md) that ends with the notice fails with
it as the reason. Communications turns that code
into a terminal, non-retried failure shown under the message in Web Chat. The wording
deliberately does not say whose limit it was: the rejection is the same whether the
Agent's or its Organization's ran out. The notice reply is kept in the runtime's
session history like any other assistant message.

## Operational

- Locally the jobs worker that `./run.sh` starts runs the same `cost-sync` job every 15 minutes ([job engine](../guidelines/operations.md#job-engine)); `cd api && uv run python -c "from api.domains.costs.sync import main; main()"` runs one pass now. Runs never overlap; a failed run is retried as its registry line says. The UI reads imported records, so calls recorded only in LiteLLM stay invisible until this job runs.
- The job runs every 15 minutes, one run at a time. `COST_SYNC_MAX_RUNTIME_SECONDS` must stay below the schedule interval: an overrunning pass does not overlap, it silently costs the next tick.
- Unlike the event reconciler, this job talks to the Kubernetes API — it reads the LiteLLM master key from the `litellm` Secret. It needs the service account, `K8S_NAMESPACE`, `K8S_KUBECONFIG_PATH` and the mounted kubeconfig, or it fails on first run with `Secret 'litellm' not found`.
- `/spend/logs/v2` needs the LiteLLM **master** key; the virtual key in `litellmApiKeySecretName` cannot authenticate it.
- The entrypoint is `python -c "from api.domains.costs.sync import main; main()"`, never `python -m`. Running the module as `__main__` re-imports it under a second name, so its `CostSynchronizer` no longer matches the class AppModule's provider bound.
- On first release in any deployment, historical totals **rise** as healing recovers spend LiteLLM dropped. That is the fix working, not a regression.
- The summary line logs the attributed/unattributed ratio and the heal backlog. A rising unattributed count means key decryption or agent bookkeeping has drifted, not that spend grew.

## Known gaps

- Cache-read token tracking is not implemented. Cached input tokens bill at roughly 12–20% of fresh input and cache writes at 120–125%, and neither LiteLLM's spend log nor our table distinguishes them.
- Per-user or per-conversation attribution is out of scope.
- The cost-per-call histogram's cheapest band also holds unhealed rows, which record $0 until the healing job reaches them.

## Boundaries

Agents own LiteLLM key creation, encryption, deletion blocking, and lifecycle status. The LiteLLM and OpenRouter infrastructure clients own remote API behavior. Costs owns the persisted record, attribution, healing, and aggregation. Conversation and Tool Call data do not feed cost calculation. Agent Activity reads `cost_record` for its own per-Agent surface and annotates it with message timing; it owns no table and changes no figure here (see [`agent-activity.md`](agent-activity.md)). [Platform Usage](platform-usage.md) reads `cost_record` and the credit ledger for its per-Organization totals and balances, and asks `MemoryBudgetAccounting.spend_outside_team_on_credit` for the healed and legacy memory spend of every Organization on credit at once; it writes nothing here. Business Value reads `cost_record` through `CostRepository` (`totals`, `spend_series`, and `spend_by_agent`, under an Organization-only `CostFilter`) to set an Organization's value against its spend. It writes nothing here, and its spend total matches this page's (see [`business-value.md`](business-value.md#organization-value)).

## Source map

| Concern                       | Authoritative source                  |
| ----------------------------- | ------------------------------------- |
| Table and response contracts  | `../../api/domains/costs/models.py`         |
| Persistence and aggregation   | `../../api/domains/costs/repository.py`     |
| Sync and healing job          | `../../api/domains/costs/sync.py`           |
| Bulk spend outside the team   | `../../api/domains/costs/memory_budget.py` (`spend_outside_team_on_credit`), `healed_spend_since_creation` and `memory_spend_since_creation` in `../../api/domains/costs/repository.py` |
| Memory spend gate             | `../../api/domains/agent_memory/spend_policy.py`, `../../api/tests/integration/test_memory_spend_gate.py` |
| Tunables                      | `../../api/domains/costs/constants.py`      |
| Org reads                     | `../../api/domains/costs/service.py`        |
| Platform reads                | `../../api/domains/costs/platform_service.py` |
| HTTP routes                   | `../../api/domains/costs/routes.py`, `../../api/domains/costs/platform_routes.py` |
| LiteLLM client                | `../../api/infrastructure/litellm/`         |
| OpenRouter client             | `../../api/infrastructure/openrouter/`      |
| Agent key lifecycle           | `../../api/domains/agents/service.py`       |
| Schedule                      | `../../api/jobs_app.py` (schedule and time limit) |
| Org budget storage and policy | `../../api/domains/organizations/llm_budget_service.py`, `../../api/domains/organizations/routes.py` |
| Agent spend limits            | `../../api/domains/agents/llm_budget.py`, `../../api/domains/agents/routes.py`, `../../api/domains/agent_settings/service.py` (default Agent limit) |
| Org budget reconciler         | `../../api/domains/organizations/llm_budget_reconciliation.py` (`make reconcile-llm-budgets`), `../../api/jobs_app.py` (schedule and time limit) |
| Spend limit UI                | `../../web/src/features/spend-limits/` (Settings → Spend limits: organization limit, default Agent limit, Agent limits table), `../../web/src/features/agents/components/agent-spend-limit-settings.tsx`, `../../web/src/features/organizations/components/llm-budget-card.tsx` (ceiling), `../../web/src/features/organizations/components/spend-limit-status.tsx` and `llm-budget-banner.tsx` (Costs page) |
| Threshold alerts              | `../../api/domains/organizations/llm_budget_alerts.py` (`make run-llm-budget-alerts`), `../../api/jobs_app.py` (schedule and time limit) |
| Budget notification email     | `../../api/domains/organizations/event_handlers.py`, `../../api/domains/agents/event_handlers.py` (Agent limits), `../../api/infrastructure/email/templates/organization-budget-template.mjml` |
| Agent-facing rejection        | `../../api/domains/agents/scripts/hermes/healthz-server.py`, `../../api/domains/agents/scripts/openclaw/healthz-server.js` |
| UI schemas, hooks, and charts | `../../web/src/features/costs/`              |
| Agent Costs tab               | `../../web/src/features/costs/components/agent-costs-panel.tsx`, composed by `../../web/src/features/agents/components/agent-detail-page.tsx` |
| Spend on the Agents overview  | `spend_for_agents` in `../../api/domains/costs/service.py` and `../../api/domains/costs/repository.py`, assembled by `../../api/domains/resource_usage/service.py` |
| Local fixtures                | `../../api/scripts/seed_cost_fixtures.py` (`make seed-costs`) |
| Investigation and evidence    | `../plans/AF-281-cost-tracking-findings.md` |
| Tests                         | `../../api/tests/unit/test_cost_sync.py`, `../../api/tests/unit/test_monthly_costs.py`, `../../api/tests/integration/test_costs.py`, `../../api/tests/integration/test_platform_costs.py`, `../../web/tests/e2e/costs.spec.ts`, `../../web/tests/e2e/platform-costs.spec.ts`, `../../web/tests/e2e/agent-detail-page.spec.ts` (Costs tab), `../../api/tests/unit/test_organization_llm.py`, `../../api/tests/integration/test_organization_llm.py`, `../../api/tests/unit/test_spend_limits.py`, `../../api/tests/integration/test_spend_limits.py`, `../../api/tests/integration/test_spend_limits_migration.py`, `../../web/tests/e2e/organization-llm-budget.spec.ts`, `../../web/tests/e2e/spend-limits.spec.ts` |

## Change impact

Changing the sync or heal predicates changes what is recorded as money, so cover them in unit tests before touching the job. Changing attribution affects agent key lifecycle, deleted-agent behavior, and the unattributed bucket. Changing the schedule requires rechecking `COST_SYNC_MAX_RUNTIME_SECONDS`. Status changes require checking both persisted AgentStatus and the cost-facing mapped labels. A new Agent-surface route must go through `_authorized_agent` and be added to the assigned/hidden bypass test in `../../api/tests/integration/test_agent_rbac.py`.

The KPIs page ([`business-value.md`](business-value.md#kpi-dashboard)) reuses `../../web/src/features/costs/format.ts`, `StatCard` from `cost-summary-cards.tsx`, and `useCostUrlFilters`, and links to Costs with its own `from` and `to`. A change to those helpers, or to the Costs page's `from`/`to` query keys, must re-run `../../web/tests/e2e/kpis.spec.ts` as well as `costs.spec.ts`.

Platform Admins select the shared Hindsight processing model in
[Platform Settings](agent-memory.md#platform-memory-processing-model). Changing
it preserves the dedicated key's budgets and existing cost records; subsequent
calls carry the chosen model with the same Organization bank attribution.
Agent chat models remain independently configured.
