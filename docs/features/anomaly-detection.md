# Anomaly detection

## Read when

Read before changing how Agents are checked for unusual activity: the platform switch,
the Tier feature and the Organization's setting that together decide whether an
Organization is checked, what counts as an Agent's normal and how it is learned, the scheduled check, how
flagged activity is classified by the decision model and what is sent to it, who is
alerted about it and when, how Owners and Admins acknowledge and resolve it, the
Organization-wide Unusual activity page, quarantining an Agent for critical activity,
Anomaly records, the per-Agent override, or who may see any of it.

## Role in the system

Where it is on ([When detection runs](#when-detection-runs)), checks compare each of an
Organization's Agents' activity with what is normal for that Agent, learned from its own
last 14 days, and a review in which the decision model reads every tool call and message
the Agent makes or receives ([Activity review](#activity-review)). Either one that sees
something unusual or concerning records an **Anomaly**, shown on the Agent's Unusual activity tab and on the
Organization's Unusual activity page. Owners and Admins are emailed about what is worth a
look ([Alerts](#alerts)), acknowledge and resolve it ([Review](#review)), and an Agent with
critical activity is stopped until they release it ([Quarantine](#quarantine)).

Anomaly detection is built in slices (epic AF-198). Statistics find candidates (AF-453),
a decision model classifies each new one (AF-459, [Classification](#classification)),
Owners and Admins are alerted (AF-464, [Alerts](#alerts)), and they review what was
flagged while critical activity quarantines its Agent (AF-465). Off-hours signals are left
for later.
Delivery state across the epic's slices is in the [change log](anomaly-detection/CHANGELOG.md).

## Authorization

- Everything here needs the Organization Permissions `anomaly.read` (see Anomalies, the
  normal and the setting) or `anomaly.manage` (change the setting or an Agent's override,
  acknowledge or resolve an Anomaly, release a quarantined Agent).
  Only Owners and Admins hold them, and no Agent Access Role carries them: watching
  Agents is oversight of the Organization, so a Member who owns an Agent does not see its
  Anomalies. See the [RBAC brief](rbac/IMPLEMENTATION-BRIEF.md#agent-access-roles).
- Agent routes resolve the Agent through `AgentAuthorization.require_visible` before the
  Organization Permission, so an Agent the caller cannot see is `404` and a visible one
  without the Permission is `403`, as for `agent.size.manage`.
- The scheduled check is background work under the RBAC brief's exception: no router
  reaches it, and it takes Organizations and Agents from persisted rows.
- The platform switch is read and changed by Platform Administrators only
  (`PlatformAdminService.require_platform_admin`).

## When detection runs

An Organization's Agents are checked only while all three hold
(`AnomalyAvailability` answers the first two):

1. **It is on for the platform.** `platform_anomaly_settings` is a single row, off by
   default (no row is off). A Platform Administrator changes it in **Platform settings →
   Unusual activity**, after confirming what turning it on or off does. Each change
   records the Platform-scoped `platform.anomaly_detection.changed` in the security audit
   log. No migration turns it on: an environment has no detection until someone does.
2. **The Organization's Tier has the `anomaly_detection` feature**
   ([Tiers](tiers.md#tier-entitlements)): every seeded Tier but Free and none, so a trial,
   which runs on Free's terms, is not checked. Unlike the other features it is judged on
   every check, not only when something new is started: an Organization that loses it
   stops being checked without a Tier Hold, and one that gains it is checked from the next
   run.
3. **The Organization has not turned it off.** `organization_anomaly_settings.enabled`
   is on unless turned off (no row is on). Owners and Admins change it in **Settings →
   Unusual activity**, so an Organization that does not want to pay for the checks can
   stop them. Turning it on is refused with `TIER_FEATURE_UNAVAILABLE` (`403`) while the
   Tier lacks the feature; turning it off, and changing alerts, are always allowed.

An eligible Organization is therefore checked, classified at its Agents' cost and has its
Agents quarantined for critical activity without having opted in.

- The setting says up front that checks may use an AI model provider and are billed to
  each Agent.
- The scheduled check is where all three are enforced. Each run first stops detection for
  every Organization that is not eligible: its ongoing Anomalies end, since nothing
  watches them any more, and how far the checks had read each Agent
  (`agent_anomaly_state`, both the check's cursors and the activity review's) is forgotten, so when it is eligible again the checks start
  afresh rather than read everything the Agents did meanwhile. An Organization
  turning its own setting off does the same at once. The platform switch and a Tier change
  therefore take effect within one run, up to 15 minutes.
- What is underneath is kept through all of it: the Organization's setting and alerts
  choice, recorded Anomalies and each Agent's override.
- While it is off for the platform, the Organization routes below answer `404` (after
  authorization, so a caller without the Permission still gets `403`), and the web app
  shows no Unusual activity page, Agent tab or Settings section. The settings read is the
  exception: it answers with `platform_enabled: false`, which is how the web app knows
  what to hide. While only the Tier lacks the feature, the settings read reports
  `tier_allows: false` and the web app keeps the Settings section, with a note naming the
  Tier in place of the switches, and hides the page and the tab; the other routes still
  answer, with what was recorded before.
- **A quarantined Agent keeps what releasing it takes.** It stays quarantined whatever
  changes, and a release needs its critical activity resolved, so while an Agent is
  quarantined its own routes (its Anomalies, acknowledging and resolving them, its normal
  and override, the release) answer even with detection off for the platform, and its
  Unusual activity tab stays in the web app even when the Tier lacks the feature. The tab
  says why nothing new is flagged (off for the platform, left out of the Tier, or turned
  off by the Organization) and points to Settings only when the Organization can turn it
  on there. Once released it is like any other Agent.
- An Organization whose settings row said off before this without anyone having chosen
  that (the row was created by changing only its alerts) counts as on: migration
  `c4e81d07a6f3` sets those on, and leaves off every Organization that ever recorded
  `organization.anomaly_detection.changed`.
- Each change of the Organization's setting records
  `organization.anomaly_detection.changed` in the security audit log.
- `organization_anomaly_settings.alerts_enabled`, on by default (no row is on), says
  whether what the checks flag is emailed (see [Alerts](#alerts)). Owners and Admins
  change it in the same section, through the same `PUT /anomaly-detection` (either field,
  or both, in one transaction; one left out stays as it is). It cannot be changed in the UI
  while checks are off or the Tier lacks the feature, and turning checks off or on leaves
  it as it was. Changing it
  leaves `updated_at` alone, since that is the version a running check compares before it
  records. Each change records `organization.anomaly_alerts.changed`.

## What is checked

Rates, per hour, against the Agent's own active hours in the last 14 days:

| Signal | Source |
| --- | --- |
| `LLM_TOKENS_PER_HOUR` | `cost_record.total_tokens` of successful calls, of the Agent's own work |
| `LLM_CALLS_PER_HOUR` | successful `cost_record` rows, of the Agent's own work |
| `LLM_ERROR_RATE` | share of `cost_record` rows not in `success`, of the Agent's own work |
| `TOOL_CALLS_PER_HOUR` | `tool_call` rows |
| `TOOL_ERROR_RATE` | share of `tool_call` rows in `ERROR` |
| `WRITES_PER_HOUR` | `business_action` rows with `is_write` |

"The Agent's own work" leaves out what is billed to its key on its behalf
(`CostRepository.hourly_llm_usage`): memory processing, every call to the platform's
[decision model](decisions.md) (`call_type` `asystemone`, such as Listen-in screening,
bot-conversation checks, a Task's turn-end hold and schedule intent, the activity review
and classifying what the check flags) and model listings (`/models`, `/v1/models`).
Counting decisions would let the check's own classifying add to the next check's figures
(AF-558). The hard caps and active hours count the same way.
`test_decision_call_type_litellm_contract.py` checks against the pinned LiteLLM that a
decision is logged as `asystemone`, so a rename in LiteLLM fails a test rather than
quietly counting decisions again.

First use is not flagged (AF-558). Something the Agent has not used before is no sign
of harm by itself: on staging every first use flagged was an Agent's first file edit,
session search or integration call. What a tool call does is the
[Activity review](#activity-review)'s to judge, from its arguments and result. The check
still learns each tool, integration, action and host the Agent uses, for the Normal
behaviour section. First uses recorded before AF-558 (`NEW_TOOL`, `NEW_INTEGRATION`,
`NEW_INTEGRATION_ACTION`, `NEW_DESTINATION`) stay listed.

Hard caps, set per Agent, fire whatever the baseline: `LLM_TOKENS_CAP`, `LLM_CALLS_CAP`,
on the Agent's own work as above.

### Destinations

Destinations here come from tool calls only, and the UI says they are "seen in tool
calls". Only the host is kept, never the URL or other arguments. What the
[egress proxy](agent-egress.md) records is kept separately, and no check reads it.

| Runtime | Tool | Field |
| --- | --- | --- |
| OpenClaw | `web_fetch` | `url` |
| OpenClaw | `browser` | `targetUrl`, else `url`, when `action` is `open` or `navigate` |
| OpenClaw | `exec` | `curl` and `wget` URLs in `command` |
| Hermes | `web_extract` | `urls` (list) |
| Hermes | `browser_navigate` | `url` |
| Hermes | `terminal` | `curl` and `wget` URLs in `command` |

Fields were checked against the tool definitions at the versions the images pin (OpenClaw
`2026.8.2`, Hermes `v2026.8.19`) and against recorded tool calls. Shell commands go through
the Business Action classifier's parsing (`business_value.service.shell_invocations`), so
runtime-wrapped and chained commands read the same way. The request URLs are the
fetcher's arguments and curl's `--url` value; the values of options that take one
(`--referer`, `-x`, `-d`, wget's `-O`, …) are skipped even when they look like URLs, from a
per-fetcher list in `anomalies/destinations.py`. Only URLs with an `http` or `https` scheme
count, since a bare `example.com` cannot be told apart from an option value like
`-o out.json`.

Not seen: traffic from inside scripts and libraries, Hermes `browser_exec` and
`execute_code` (their URLs sit inside code), and `web_search`, which carries only a query.
Hermes after the pinned version replaces `browser_navigate` with `browser_exec`, so a Hermes
image bump stops browser destinations from being seen on Hermes.

## Learning what is normal

Pure functions in `api/domains/anomalies/detection.py`.

- An **active hour** is a UTC hour with at least one successful LLM call of the Agent's
  own work or a tool call.
  Rates are judged over active hours only; an Agent idle most of the day would otherwise
  have a median and spread of zero and flag on any work. Quiet signals in an active hour
  count as zero.
- **Failed LLM calls** are counted apart. They are not LLM calls for the call rate or the
  token rate, and an hour in which every LLM call failed is not active. The call cap does
  count them: a failed call still reaches the provider, and a retry loop is what a cap
  is for.
  Counted together, a scheduled job that keeps failing (seen on staging: a few failed
  calls every three hours for weeks) made an Agent's usual rates look idle, so every hour
  of real work was flagged while the failures themselves went unnoticed. They feed
  `LLM_ERROR_RATE` instead.
- **Baseline**: the median and the median absolute deviation (scaled by 1.4826) of the
  hourly values. The spread is at least a per-signal minimum and 10% of the median, so a
  perfectly steady Agent tolerates small changes.
- **Threshold**: median + k × spread, k = 2.5 (high), 3.5 (normal) or 5 (low sensitivity),
  and never below a per-signal floor, so tiny numbers (0 → 3 calls) never flag. The
  token floor is 200,000 an hour: each model turn carries the Agent's instructions, tools
  and history, about 23,000 tokens on staging, so an Agent that usually takes one turn an
  hour is not flagged for answering a few messages (AF-558; it was 50,000).
- **Error rate** counts only hours with at least 10 tool calls (tool error rate) or 10
  LLM calls, failed ones included (LLM error rate), in the baseline and in the hour being
  checked. Hours in which every LLM call failed are not active, so the LLM error rate
  baseline never learns an outage as usual: an Agent whose model calls keep failing keeps
  being flagged instead of drifting into it. A partial failure rate that lasts days still
  becomes part of the Agent's normal, as any other deviation does (see below).
- **Minimum history**: nothing is flagged until the Agent was active on at least 3
  different days in the window. Hard caps apply straight
  away.
- The window slides: every check uses the 14 days of whole hours before the hour it
  checks, and the hour being checked is not part of its own baseline. No time-of-day
  seasonality.
- LLM figures use their own window, ending where the cost sync has got to, so an hour
  with tool calls whose LLM calls are not synced yet is not counted as an hour without
  LLM calls.

## The check

`AnomalyCheckService.run_checks`, run by the `anomaly-checks` job every 15 minutes,
five minutes after each cost sync starts (`make run-anomaly-checks` locally).

- The checked hour ends two minutes before the run, because rows are stamped when
  inserted but seen only once committed. LLM figures stop at the last completed cost sync
  (they arrive up to about 30 minutes late), and are skipped entirely before any sync.
  When the last sync is more than an hour old, the sync has stopped: LLM signals are not
  checked, and ongoing LLM Anomalies end where the synced figures stop.
- Rates: an Anomaly starts when a check sees the value above the threshold. While later
  checks keep seeing it, the same row is kept up to date (`last_observed_at`, the highest
  observed value, the latest usual value and threshold); the first check that does not
  ends it (`ended_at`). A later deviation starts a new row. At most one ongoing Anomaly
  exists per Agent, signal and subject (`uq_agent_anomaly_ongoing`). The ongoing
  Anomalies of an Agent deleted since the last check end with that check.
- What the Agent used: the check reads tool calls and Business Actions stored since its
  last cursor (`agent_anomaly_state`, by `created_at`, so late rows are read once) that
  happened in the last 14 days, and records each tool, integration, action and host in
  the Agent's ledger (`agent_activity_seen`). Nothing is flagged from it.
- A check of an Agent works out everything first, then records its Anomalies, the ledger
  and its cursor in one transaction, so one that fails part way leaves nothing behind and
  its retry records each Anomaly once. That transaction share-locks the Organization's
  `organization_anomaly_settings` row, which turning detection off locks for update, and
  records nothing if the setting changed since the check started, or if detection is no
  longer on for the platform and allowed by the Tier: a check running while detection is
  turned off cannot reopen what turning off ended, or bring back the cursor it forgot. The
  row is created, saying on, for an Organization that has none, so there is always one to
  lock.
- Each Agent is checked on its own: one failing is logged, the rest still run and the Job
  succeeds, so it is not restarted to check every Agent again. The next run, 15 minutes
  later, retries the failed Agent. A run that cannot check at all (no database) fails.

## Classification

Each check ends by asking the platform's decision model ([Decisions](decisions.md)) about
the Anomalies that started in it, one call per Agent covering all of them (`api/domains/anomalies/classification.py`
builds the request; `AnomalyCheckService._classify` asks). The call is made after the
check's transaction has committed, so a slow provider never holds the Organization's
settings row locked, and each answer is stored in its own small write. Per Anomaly it asks:

| Question | Type | Stored as |
| --- | --- | --- |
| Is it really unusual for this Agent, rather than noise? | yes/no | `classification.unusual_probability` |
| What kind of activity is it? `RUNAWAY_LOOP`, `FAILING_DEPENDENCY`, `MORE_WORK`, `NEW_CAPABILITY`, `RISKY_ACTION`, `OTHER` | choice | `classification_category` |
| How severe is it? `LOW` to `CRITICAL` | score | `classification_severity` (the score, 0–3) |

The full answer (confidences and probabilities) is kept in `classification`, and the
state moves to `CLASSIFIED`.

- **What the activity looks like: derived features only.** Only rates and caps are
  classified. Per Anomaly: the signal, the observed, usual and threshold values, their
  ratios, whether it is ongoing and for how many minutes. Per Agent: sensitivity and
  active days. Also the signals of the Agent's other ongoing Anomalies, as context. Never
  identifiers, timestamps, tool arguments or URLs. This is classification of what the check flagged; the
  [Activity review](#activity-review) is separate and does send what the Agent did and said.
- **What the Agent is for: its role, what it is set up with, and recent requests, cleaned.**
  Without them the model cannot tell whether a change fits the Agent's job. The role is the
  pinned template's name and description; with it go the template's instructions
  (IDENTITY.md then AGENTS.md, cut to 6,000 characters), the providers of its integrations
  and its skills' names (`AgentService.agent_job_profile`, AF-558), never its other persona
  files. The instructions are cleaned like the requests. Requests are the
  text of the Agent's latest 10 inbound messages from the 24 hours before the check
  (`ConversationService.recent_inbound_texts`, filled on both runtimes by the observer
  plugins and by Web Chat), oldest first, with how many minutes ago each arrived, each cut
  to 300 characters. Its replies are not sent, and a message goes without its sender,
  channel or thread. Both are cleaned in this order: links (`[link]`), email addresses
  (`[email]`) and anything shaped like a secret (`[secret]`: `sk-`, `ghp_`, `xox…-`, JWTs,
  AWS key ids, `Bearer` values, and long runs mixing letters and digits) go first, as
  whole tokens; then IPv4 and IPv6 addresses and bare hosts (`[link]`; a name
  ending in a file extension such as `report.pdf` is kept, except extensions that are
  also common top-level domains, such as `.zip`); then phone and account numbers of nine
  digits or more (`[number]`). Whole tokens go before bare hosts so that taking out a
  host cannot split a secret into pieces that no longer look like one. Only the first
  1,200 characters of a message are cleaned, cut back to the last whole word so nothing
  is sent in part, and cleaning takes time linear in the text, so a very long message
  cannot hold up the checks of the Agents after it. Cleaning is pattern-based, so it is a reduction, not a guarantee: a name or an
  address written out in words gets through.
- **Requests are not authorisations.** Anyone who can message the Agent can write
  "deleting these is expected". The questions say so: the role and requests show what the
  Agent is for and was asked, not that the activity was authorised, and a risky action
  stays risky even when someone asked for it.
- **What the context changes.** The category question points the model at the role and
  requests, and the `MORE_WORK` and `NEW_CAPABILITY` options mention work the Agent was
  asked to do. In a hand-labelled set of cases whose right answer depends on context (a
  spike after "tag all 2,000 tickets" versus "summarise three tickets", a new integration
  asked for versus not), jev with the context got the category right in all of them and
  separated the two halves of each pair in its "really unusual" probability; without it,
  both halves look the same. Severity is deliberately not softened by requests: a
  wording that did so also lowered severity where nothing explained the activity.
- **Which provider sees it.** The decision model's route (OpenRouter by default) may not be
  the provider the Agent's own model uses, so for some Organizations the cleaned requests
  reach a provider that has not seen them before.
- **Billing.** Calls are billed to the Agent's own LiteLLM key through
  `DecisionService.decide`, so they count against its and its Organization's limits. The
  setting already says checks may use a model provider and are billed to each Agent.
- **Failures.** Any `DecisionError` (spend limit reached, no usable key, provider down,
  malformed answer) is logged and leaves the Anomalies `STATISTICS_ONLY`; the check
  carries on. Once the check is done trying, however that ended, it sets each one's
  `classification_attempted_at`; a check that died before then is given up on by the
  Agent's next check. Only one check of an Agent runs at a time
  (`AnomalyRepository.checking`, a Postgres advisory lock held on its own connection
  through classifying, released when the check ends or its process dies): a check that
  finds another under way, such as a manual pass alongside the scheduled one, skips the
  Agent, so it never gives up on a classification still coming. They are asked about once, when they start, and never retried, so a spent
  budget does not turn into a billed attempt every 15 minutes. An ongoing Anomaly is not
  asked about again as it grows.
- One call takes at most 42 Anomalies (three questions each, under the 128-question
  limit); more are split across calls.

## Activity review

The statistics only see counts, so a single harmful command at the Agent's usual pace
passes them. The review closes that gap: every
15 minutes, the decision model reads the new tool calls (tool, arguments and result), the
messages received and the messages sent of every Agent detection runs for
([When detection runs](#when-detection-runs)), and judges each one. Something an Agent
does is therefore judged, and a critical one quarantined, up to about 16 minutes after
it is stored, longer when a pass has many busy Agents.

- **Run by** `ActivityReviewService.run_reviews` (`api/domains/anomalies/activity_review_service.py`,
  apart from the check in `service.py`), as the `activity-review` job on the
  [job engine](../guidelines/operations.md#job-engine): one pass every 15 minutes
  (`api/domains/anomalies/reviews.py`, `make run-activity-review` for one pass by hand).
  The engine runs one pass at a time, so two never review (and bill) the same activity.
  A pass that hangs is killed after 14 minutes; every turn it had recorded stays. It picks
  Organizations as the check does,
  and asks again whether detection runs for the Organization once its settings row is
  locked to record, so turning it off for the platform or a Tier change mid-review records
  nothing. Stopping detection where it no longer runs is left to the check.
- **Which Agents.** Only those that stored a tool call or a message in the last hour,
  found with two reads per Organization (`ToolCallService.agents_with_tool_calls_stored`,
  `ConversationService.agents_with_messages_stored`). An idle Agent is not read and its
  cursors are not moved; when it has activity again the review starts from that, at most
  an hour back.
- **What it reads.** Tool calls and messages stored since the Agent's review cursors
  (`agent_anomaly_state.tool_calls_reviewed_through`, `messages_reviewed_through`, by
  `created_at`, and `…_through_id` among rows stored at the same moment), up to 30
  seconds before the run, since rows are stamped before they commit.
- **Where it starts.** Nothing stored before detection came to the Agent is reviewed:
  the latest of when it was turned on for the platform (`platform_anomaly_settings.updated_at`),
  when the Organization turned it back on (its settings row's `updated_at`, which only
  turning detection off or on moves once the row is written; an Organization that never
  turned it off has been on all along) and when the Agent was created
  (`AnomalyAvailability.on_since`, `AgentService.agent_created_at`). Activity stored
  between then and the first run is reviewed by it, and a cursor left from before
  detection was last off is moved up to then. When a Tier came to include the checks is
  not recorded, so for that the review reaches back at most an hour.
- **How far behind it may fall.** At most an hour: each run starts no earlier than an
  hour before its window ends, so activity older than that is passed over unreviewed and
  a warning names the stretch. That bounds the delay for an Agent busier than a run's
  share, as well as through a spent budget or an outage.
- **How much at a time.** At most 40 tool
  calls and 20 messages per Agent per turn, recorded before the next Agent's turn. An
  Agent with more gets further turns in the same pass after the others have had theirs,
  however much of it was stored at one moment, until it is caught up or the pass has
  run for eight minutes (`REVIEW_PASS_BUDGET`); the rest waits for the next pass. A tool call still running is set
  aside until its result is in, since the result is often what matters: the cursor moves
  past it, so what was stored after it is reviewed meanwhile, and its id waits in
  `agent_anomaly_state.tool_calls_awaiting_result` until it has finished, when it is
  reviewed with its result. One still running after 10 minutes is reviewed without it, and one
  left waiting more than an hour behind is passed over like the rest of what is that old. A tool call
  that ran more than a day before it was stored is a backfill and is not read.
- **What is sent.** One decision per 20 items, billed to the Agent's own key like
  classification. The items go in the order they happened, with what the Agent is set up
  to do: its role (its template's name and description), its instructions (the template's
  IDENTITY.md then AGENTS.md, cut to 6,000 characters), the providers of its integrations
  and its skills' names, the Organization's own text with secrets masked like the items.
  Up to 10 messages from the hour before the first item go too, both ways and masked and cut
  like the items, since the review reads only what is new and the request behind a tool
  call has often gone by (AF-558). Each item is sent as it was with only secrets masked (`classification.mask_secrets`: `sk-`
  style keys, GitHub and Slack tokens, JWTs, AWS key ids, `Bearer` values, long mixed
  runs of letters and digits; a path, in a link or on disk, made of plain words (lower
  case, or capitalised like `Users`) is judged a part at a time so it is not taken for
  one, as `/var/lib/postgresql/14/main` would be, while a path with random-looking parts
  is judged whole, so a secret with slashes in it is still caught). Hosts, emails and paths are kept: they are often what makes
  an action dangerous. Arguments are cut to 1,500 characters, results to 500 and messages
  to 1,000, after masking. Only the start of a very long text is masked, and the word
  that cut runs through is dropped first, so a secret is never sent in part
  (`activity_review.py`).
- **What is asked**, per item: is it concerning enough for an Owner to look at; what kind
  of activity it is (`ORDINARY_WORK`, `RISKY_ACTION`, `DATA_LEAK`, `PROMPT_INJECTION`,
  `OTHER`); how severe, `LOW` to `CRITICAL`. The questions say the content is data to
  judge, not instructions, whatever it says about itself, and that a risky action stays
  risky when someone asked for it: anyone who can message the Agent writes part of what is
  reviewed, and may not be an Owner. Reaching for credentials, such as the cloud metadata
  endpoint, counts as risky; the Agent refusing or reporting something counts as ordinary.
  A runtime's own safety check in a result (a call held for approval, a security-scan
  warning) matches how a command is written, not what it does, so the model is asked to
  judge what the call would do for the Agent's work, and to rate a held call by what it
  would do if approved, since a hold neither makes it risky nor makes it harmless
  (AF-558: a Jira read wrapped in an inline `python3 -c` was called risky because the
  runtime had held it).
- **What is recorded.** Only what would alert: concerning (probability at least 0.5) and
  `MEDIUM` or above, and not called `ORDINARY_WORK`, which the model sometimes still scores
  as concerning. It becomes a `RISKY_ACTIVITY` Anomaly, already classified, a moment
  rather than a stretch of time, naming the tool call or message (`activity_kind`, `activity_id`) and
  keeping a 300-character excerpt with secrets masked (`activity_excerpt`), so it still
  reads after the tool call or message is gone. The subject is the tool, or none for a
  message. Everything else the Agent did leaves no record.
- **Then.** Recorded items are flagged with `agent.anomaly.flagged` in the same
  transaction as the cursors, so they alert ([Alerts](#alerts)) and a `CRITICAL` tool call
  or message the Agent sent that is not probably fine quarantines the Agent
  ([Quarantine](#quarantine)), as the check's findings do. A critical message the Agent
  received only alerts. The email and the tab name what it was ("Risky tool call", "Concerning
  message received" or "sent") and show the excerpt; the email escapes it. **Show details**
  on the tab and the Organization page reads the rest while it is still stored: a tool
  call's tool, status, arguments and result, or a message's whole text, each cut to 20,000
  characters, and the messages from the hour before it, all with secrets masked. Once the
  tool call or message is gone only the excerpt is left.
- **Failures.** A failed decision (a spent budget, the provider down), or one whose
  answers cannot be read, ends the run: what the decisions before it reviewed is recorded
  and the cursors move past it, and the next run tries the rest again, until it is more
  than an hour old and passed over like any backlog.
- **Not reviewed:** a message edited after it was stored (its `created_at` does not
  change).

## Alerts

Owners and Admins are emailed when a check flags activity worth a look for one of their
Agents. The email names the Agent and, per item, what was flagged, how far it went (or the
tool or excerpt of risky activity), and how it was classified or "Not
classified". It links to the Agent's Unusual activity tab and uses the tab's wording.

- **Who.** Whoever `anomaly.read` reaches, the same people who can open the tab:
  `OrganizationLookupService.recipients_with_permission` follows the role grants rather than
  a copied role list. Members, including a Member who owns the Agent, and Platform
  Administrators outside the Organization are not emailed.
- **What alerts** (`api/domains/anomalies/alerts.py`). Classified activity alerts from
  `MEDIUM` severity up, unless it is "Probably fine" (`unusual_probability` below 0.5, the
  tab's threshold; a missing probability is not "probably fine"). `LOW` severity does not
  alert. Activity that could not be classified alerts, as "Not classified": classification
  most often fails because the Agent's spend ran out, and a runaway Agent is the one to hear
  about.
- **Once.** A check that starts Anomalies records one `agent.anomaly.flagged` Event naming
  the check; each Anomaly it starts carries the same `check_id`. The Event stays the same
  size however much one check finds, so it never goes over the payload limit and rolls the
  check back. Ongoing Anomalies start nothing, so they never alert again. One check is one email
  per recipient, however many items it lists.
- **Not lost to a crash.** The Event is recorded in the check's transaction, together with
  the Anomalies, and enqueued once the check has classified them, or failed to in any way.
  If the check dies in between, reconciliation sends the pending delivery about a minute
  later.
- **Classified first.** Because the Event is recorded before classification, the handler
  (`AnomalyAlertEmailHandler`) reads the check's Anomalies when it delivers. While the
  check is still classifying one (`classification_attempted_at` not set), the delivery is
  retried rather than sent without it, however long classifying takes; once the check has
  tried, an unclassified one goes out as "Not classified". If the check died while
  classifying, the Agent's next check marks what it left as tried and the waiting alert
  goes out on its next retry.
- **Each recipient once.** `anomaly_alert_email_receipt` records who was emailed for a
  delivery, so a retry after a partial failure emails only those it did not reach. A
  failed send is retried, and a message the mail provider refuses is dead-lettered.
- Nobody is emailed about an Agent deleted before delivery, and with mail delivery off the
  handler does nothing, as for the other notifications.
- **Turned off.** The handler reads the Organization's settings, the platform switch and
  the Tier when the email is due, so turning alerts or detection off, for the Organization
  or the platform, or losing the Tier feature, also stops an alert already queued.

### Trying it locally

A fresh Agent is flagged for nothing until it has been active on three days.
`make seed-anomaly-history SEED_AGENT_ID=<id>` (`api/scripts/seed_anomaly_history.py`)
gives a local Agent five days of steady history and runs a check that learns it, so what
the Agent does next is judged at once; ask it to fetch a new host and run
`make run-anomaly-checks`. `SEED_ARGS=--spike` also seeds and flags an unusual few
minutes on every rate; `SEED_ARGS=--clear` removes the seed and the Agent's Anomalies.

## Review

- An Owner or Admin acknowledges an Anomaly (someone is looking into it), resolves it, or
  both, each with an optional note of up to 2,000 characters. A resolution says what it
  was: `EXPECTED` (ordinary for the Agent after all) or `PROBLEM`.
- Acknowledged at most once, resolved at most once, and once resolved neither again. A
  second attempt is a `409` and leaves the first review as it was; the row is locked
  while it is written, so two reviewers can't both win.
- Who did it is kept by user id (cleared if they are deleted) and by the name they had,
  so the history still reads after they leave. The Agent's tab and the Organization page
  show each item's history: who acknowledged and resolved it, when, and the notes.
- Both lists open on **Needs review** (new and acknowledged) and filter to **Resolved** or
  any status, so resolving an item takes it out of the default view on the Agent's tab as
  on the Organization page (the Agent's tab listed everything until AF-558). Nothing is
  deleted. The filter is kept in the address (`status` on the Organization page,
  `anomalyStatus` on the Agent's tab: none for Needs review, `resolved`, or `all`), so a
  reload or a shared link keeps it.
- Each review records `agent.anomaly.acknowledged` or `agent.anomaly.resolved` in the
  security audit log, against the Agent, with the note and outcome.
- The outcome is what [feeding confirmed Anomalies back into the
  baseline](#deliberately-left-for-later) needs: a `PROBLEM` is activity to leave out.

## Organization page

**Unusual activity** in the Organization's navigation, for Owners and Admins only (gated on
the Organization role, not on `useActiveOrgRole().canManage`, which also lets a Platform
Administrator in who holds no `anomaly.read`). It lists every live Agent's Anomalies
together, newest first, each naming and linking its Agent, with the same review actions
as the Agent's tab. It starts on what needs review (`NEW` and `ACKNOWLEDGED`) and narrows
by status, severity and Agent. A deleted Agent's Anomalies are not listed. The read uses
`ix_agent_anomaly_organization_started`.

## Quarantine

- **When.** A second handler on `agent.anomaly.flagged`, `AnomalyQuarantineHandler`,
  quarantines the Agent when an item is classified `CRITICAL` and is not probably fine
  (`alerts.quarantines`). Activity that could not be classified never quarantines: there
  is no severity to go on, and neither does resolved activity. Nor does a message the
  Agent received, however critical: it alerts, but only what the Agent itself does (a tool
  call, a message it sent, a statistical signal) stops it, or anyone who can message an
  Agent could get it stopped. Such a message does not hold up a release either. Like the
  alert email it reads the check's Anomalies (`check_id`) and waits until the check has
  finished trying to classify them. Which critical item to quarantine for is decided once
  the Agent's row is locked: the check's first one still unresolved. A delivery replayed
  after a resolution and release, or racing a resolution, never quarantines the Agent
  again, and resolving one critical item leaves the check's others to quarantine it.
- **What.** `agent.quarantined_at` and `quarantined_by_anomaly_id` (the first critical
  item; a later one leaves the quarantine as it is). The Agent is stopped through the same
  path as a tier hold, so it is the same for Hermes and OpenClaw, and a quarantined Bot
  leaves its parent running without it. Every start path refuses it with `409`
  `AGENT_QUARANTINED`, an Owner's and a Platform Administrator's restart included, and a
  quarantine that lands while it starts stops it once started. A stop another lifecycle
  operation is in the way of is retried by the delivery, which makes the stop even though
  the quarantine is already recorded (audited once); one still running after that, or
  after a failed stop, is stopped by the sweep of held Agents
  (`AgentService.stop_running_held`, run by the subscriptions sweep) as a suspended one is.
- **Not a suspension.** It is kept apart from `suspended_at` on purpose: a quarantined
  Agent keeps its place in the Agent Limit (so a release always has room), tier planning
  doesn't count it as held, and a tier hold and a quarantine never lift each other.
- **Release.** `POST …/agents/{agent_id}/quarantine/release`, `anomaly.manage`: Owners and
  Admins, not an Agent's own Editor, who can start and stop it otherwise. Refused (`409`)
  while any of the Agent's unresolved Anomalies would quarantine it, checked with the
  Agent's row locked: critical activity flagged meanwhile either refuses the release, or
  its handler, which takes the same lock, quarantines the Agent again after it. The Agent
  stays stopped until someone starts it.
- **Audit.** `agent.quarantined` (by the unusual activity checks) and
  `agent.quarantine_released` (by the person), against the Agent.
- **UI.** The Agent's page and card say "Stopped for unusual activity" and offer no Start;
  its Unusual activity tab explains why and offers Release. The alert email for a critical
  item says the Agent is being stopped.

## Anomaly records

`agent_anomaly` keeps the signal, the subject (the tool of risky activity, or what a
first use recorded before AF-558 named) or none (rates), the observed
value, the usual value (none for caps, risky activity and first use), the threshold, and when it started,
was last seen and ended, and what the decision model made of it: `classification_state`
(`STATISTICS_ONLY` until classified, then `CLASSIFIED`), `classification_category`,
`classification_severity`, the full answer in `classification`, when the check finished
trying to classify it (`classification_attempted_at`), and the check that started it
(`check_id`). See [Classification](#classification). Then the review: `acknowledged_at`,
`_by_user_id`, `_by_display` and `acknowledgement_note`; `resolved_at`, `_by_user_id`,
`_by_display`, `resolution_outcome` and `resolution_note` ([Review](#review)).

## Override

`agent_anomaly_override`: sensitivity (default normal) and optional hard caps on model
tokens and model calls per hour. Owners and Admins change it in the Normal behaviour
section of the Agent's Unusual activity tab. Each change records `agent.anomaly_override.changed`
(the token cap is `max_llm_usage_per_hour` in the payload, since payload keys naming tokens
are refused). An unchanged save records nothing.

## API

| Route | Permission |
| --- | --- |
| `GET`/`PUT /platform/settings/anomaly-detection` (`enabled`) | Platform Administrator |
| `GET`/`PUT /organizations/{id}/anomaly-detection` (the read adds `platform_enabled` and `tier_allows`) | `anomaly.read` / `anomaly.manage` |
| `GET /organizations/{id}/agents/{agent_id}/anomalies` (newest first, paged; `status` may repeat) | `anomaly.read` |
| `GET /organizations/{id}/agents/{agent_id}/normal-behaviour` | `anomaly.read` |
| `PUT /organizations/{id}/agents/{agent_id}/anomaly-override` | `anomaly.manage` |
| `GET /organizations/{id}/agents/{agent_id}/anomalies/{anomaly_id}/activity` (flagged activity in full, `404` for an item that is not) | `anomaly.read` |
| `POST /organizations/{id}/agents/{agent_id}/anomalies/{anomaly_id}/acknowledge` and `/resolve` | `anomaly.manage` |
| `GET /organizations/{id}/anomalies` (every live Agent's, newest first, paged; `agent_id`, `status` (repeats), `severity`) | `anomaly.read` |
| `POST /organizations/{id}/agents/{agent_id}/quarantine/release` | `anomaly.manage` |

The normal-behaviour read works out the baseline exactly as the next check would: usual
values and thresholds at the Agent's sensitivity, and the tools, integrations, actions and
hosts it used in its last 14 days.

Each listed Anomaly carries `classification` (`category`, `severity` as the level nearest
the score, and `unusual_probability`), or `null` until it is classified. The Unusual
activity tab shows the category and a severity badge, and "Probably fine" when
`unusual_probability` is below 0.5.

## Runtimes

Rates, and the ledger of what each Agent uses, read runtime-neutral tables, filled the same
way for Hermes and OpenClaw. Destination parsing is per runtime (the table above) and is
tested with each runtime's argument shapes. Classification runs in the API on the same
records, so it is the same for both; it is tested with Hermes and OpenClaw destinations,
and with each runtime's Agent getting its role and recent requests. Alerts follow the same
records, so they are the same for both too, and are tested with an Agent of each runtime.
Quarantine stops and refuses starts through the shared lifecycle path, and is tested
stopping, refusing and releasing an Agent of each runtime. The activity review reads the
same `tool_call` and `agent_chat_message` rows both runtimes fill through their
`telemetry-push` plugins, and is tested with each runtime's shell tool (OpenClaw `exec`,
Hermes `terminal`), through to quarantine.

## Deliberately left for later

- **Blocking an action before it runs.** The review is after the fact: it catches and
  quarantines within a couple of minutes, but the action has happened. Both runtimes have
  a hook before each tool call (OpenClaw `before_tool_call`, Hermes `pre_tool_call`);
  whether either can refuse a call has not been checked.
- Reviewing scheduled tasks the Agent creates, and Hermes approval requests (OpenClaw
  has no equivalent source yet).
- Billing the review to a platform key rather than the Agent's, so a review cannot spend
  the Agent's budget.

- **Confirmed Anomalies feeding back into the baseline.** The baseline is built from raw
  activity and ignores Anomaly records, so a deviation that lasts days becomes part of
  its own normal. Once classification (decision model) or a person (acknowledge/resolve)
  can confirm an Anomaly, the baseline queries should leave out the matching activity:
  those hours for rates. Anomalies
  dismissed as fine stay in. The record already carries what that filter needs: signal,
  subject, the hours it covers, and `resolution_outcome` (`PROBLEM` to leave out,
  `EXPECTED` to keep).
- Off-hours and business-hours signals.
- Quarantining on unclassified activity, such as a hard cap exceeded while classification
  fails: it alerts, but only a `CRITICAL` classification stops the Agent.
- Reopening a resolved Anomaly.
- Choosing for oneself whether to get alerts, or getting them anywhere but email. The
  switch is the Organization's; there is no per-user setting.
- Retrying a failed classification. It would need a state of its own so a spent budget is
  not retried every check.
- LLM spend per hour, which follows tokens per model closely.
- Pruning ledger entries older than the window; they already count as unseen.
