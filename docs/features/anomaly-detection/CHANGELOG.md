# Anomaly detection — change log

Status: Active
Epic: AF-198
Related context: [`../anomaly-detection.md`](../anomaly-detection.md), [`../rbac/IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md), [`../../guidelines/epics.md`](../../guidelines/epics.md)

## Current state

- Delivered:
  - the platform decision model and `DecisionService.decide` (AF-449);
  - the platform switch, the `anomaly_detection` Tier feature and the Organization's setting, which together decide whether an Organization is checked; the setting tells Owners that checks may be billed to each Agent;
  - the scheduled statistics-only check: rates against each Agent's own last 14 days and hard caps on model tokens and calls; it no longer flags first use of tools, integrations, actions and hosts (AF-558), but still learns them for Normal behaviour;
  - Anomaly records; each new one is classified once by the decision model (kind, severity, how likely it is really unusual), billed to its Agent, and stays `STATISTICS_ONLY` if that call fails (AF-459);
  - the per-Agent override, and the Agent's Unusual activity tab for Owners and Admins, which shows each item's classification;
  - email alerts to Owners and Admins about newly flagged activity of `MEDIUM` severity or above that is not probably fine, or that could not be classified, unless the Organization has turned the emails off (AF-464);
  - acknowledging and resolving flagged activity with notes and an outcome, the Organization-wide Unusual activity page, and quarantining an Agent for critical activity until it is released (AF-465);
  - the activity review: every 15 minutes the decision model reads the new tool calls of each Agent detection runs for and messages, secrets masked, and what it finds concerning is flagged, alerts, and quarantines when critical (AF-499).
- In transition: nothing.
- Next: nothing planned in the epic.
- Later: off-hours signals; confirmed Anomalies feeding back into the baseline; blocking risky tool calls before they run.
- Blockers: none.

## Changes

### 2026-12-18 — AF-558 (fewer false flags)

- Fixed: the model-rate signals count only the Agent's own work. Every decision-model call (such as Listen-in screening, bot-conversation checks, a Task's turn-end hold and schedule intent, the activity review and classification) and model listings billed to its key are left out like memory processing; on staging they were up to 40% of a flagged Agent's model calls. `test_decision_call_type_litellm_contract.py` checks against the pinned LiteLLM v1.108.6 that a decision is logged as `asystemone`.
- Changed: the token rate's floor is 200,000 tokens an hour, not 50,000. Every turn carries about 23,000 tokens, so three turns flagged an Agent that usually takes one.
- Changed: the activity review judges what a call would do, not the runtime's safety hold on it, and rates a held call by what it would do if approved.
- Changed: an Agent's Unusual activity tab opens on Needs review with a Status filter, as the Organization page does, kept in the address as `anomalyStatus` so a reload or shared link keeps it, and its list endpoint takes `status`.

### 2026-12-16 — the activity review every 15 minutes

- Changed: the review runs every 15 minutes as the `activity-review` job, not every minute as its own Deployment ([platform jobs](../platform-jobs/CHANGELOG.md)). Activity is judged, and a critical one quarantined, up to about 16 minutes after it is stored.
- Changed: a pass reads only Agents that stored a tool call or message in the last hour, and gives an Agent with more than 40 tool calls or 20 messages further turns in the same pass, for up to eight minutes.

### 2026-12-16 — AF-562 (decisions from the activity review)

- Fixed: the activity review was not given `LITELLM_BASE_URL`, so every decision failed as unavailable before a request was made, and on staging nothing was reviewed. The address now comes from the shared Secret (from `litellmBaseUrl`), which every platform workload reads, instead of each workload's own env, so the activity review, the anomaly check's CronJob and any new workload have it. Chart 0.28.1.

### 2026-12-14 — AF-558 (the review's view of the Agent's job)

- Changed: the activity review is told what the Agent is set up to do, its template's instructions, its integrations and its skills, and the messages from the hour before what it reviews, so ordinary use of its own integrations is no longer taken for risky activity. What is recorded is unchanged; each decision is larger, by up to about 16,000 characters, and billed to the Agent as before.
- Changed: first use is no longer flagged. A tool, integration, action or host the Agent has not used before was no sign of harm by itself (on staging every one flagged was ordinary work); what a call does is the activity review's to judge. The check still learns what each Agent uses. First uses already recorded stay listed. Classification of the check's findings, now rates and caps only, is also told the Agent's instructions, integrations and skills, cleaned like its role; holding a new destination's host back from it went with first use.
- Added: `GET …/anomalies/{anomaly_id}/activity` and **Show details** on risky activity: the full tool call (tool, status, arguments, result) or message and the messages before it, secrets masked, while it is still stored.

### 2026-12-04 — platform switch and Tier feature

- Changed: detection now runs for an Organization only while it is on for the platform (new `platform_anomaly_settings`, off by default, changed by a Platform Administrator in Platform settings → Unusual activity, audited as `platform.anomaly_detection.changed`), its Tier has the new `anomaly_detection` feature (every seeded Tier but Free and none), and the Organization has not turned it off. The Organization's setting was off unless turned on and is now on unless turned off, so eligible Organizations are checked and billed for classification without opting in.
- Changed: each scheduled check first stops detection for Organizations no longer eligible, so the switch and Tier changes take effect within one run. While it is off for the platform the Organization routes answer `404`, except the settings read, which says `platform_enabled: false`, and the routes of an Agent that is quarantined, so it can still be resolved and released; its Unusual activity tab stays for the same reason.
- Upgrade note: no migration turns the switch on, so an environment that had Organizations opted in stops checking them at deploy until a Platform Administrator turns it on. Organizations on Free that had opted in are no longer checked. Migration `c4e81d07a6f3` counts settings rows that said off without a recorded choice as on.

### 2026-12-03 — AF-465 (several critical items)

- Fixed: when one check flagged several critical items, the handler picked the first and, if it was resolved before the Agent was locked, stopped there, leaving the Agent running with the others unresolved. The item is now chosen under the lock, the check's first still unresolved (`AgentService.quarantine(choose=…)`, was `still_applies`).

### 2026-12-02 — AF-465 (quarantine races)

- Fixed: a quarantine retried because the Agent was busy reported success without stopping it, as the quarantine was already recorded; the retry now makes the stop, and the held-Agent sweep (`stop_running_held`, was `stop_running_suspended`) stops quarantined Agents left running too. A release checked for unresolved critical activity before locking the Agent, so activity flagged in between was released anyway; the check now runs under the lock (`ensure_releasable`). A replayed or racing delivery quarantined the Agent again for activity already resolved; the handler skips resolved items and asks again under the lock (`still_applies`).

### 2026-12-02 — AF-465 (agent summaries)

- Fixed: the slim Agents list (`GET …/agents/summaries`), which the dashboard reads, left out `quarantined_at`, so a quarantined Agent's card never said it was stopped for unusual activity. `AgentSummaryRead` and the UI's `AgentSummarySchema` now carry it.

### 2026-12-01 — AF-464 (overlapping checks)

- Fixed: a check overlapping another of the same Agent, such as a manual pass alongside the scheduled one, could give up on the first check's classification and send its alert as not classified before the answer came back. One check of an Agent now runs at a time (`AnomalyRepository.checking`); one that finds another under way skips the Agent.

### 2026-11-29 — AF-499 (activity review)

- Delivered: every minute, the decision model reviews the new tool calls of each Agent detection runs for (the platform switch, its Tier and its Organization's setting) (with arguments and results), the messages it received and the messages it sent, in order, billed to the Agent, with only secrets masked. What it finds concerning from `MEDIUM` severity up is recorded as `RISKY_ACTIVITY`, naming the tool call or message with a masked excerpt, and flagged like the check's findings, so it alerts and a `CRITICAL` one quarantines the Agent. The tab, the Organization page and the email name what it was and show the excerpt. Same for Hermes and OpenClaw.
- Changed: signal `RISKY_ACTIVITY`; `agent_anomaly.activity_kind`, `activity_id`, `activity_excerpt` and `agent_anomaly_state.tool_calls_reviewed_through`, `messages_reviewed_through`, `tool_calls_awaiting_result` (migration `c5a1e7d3b9f2`); `activity` on Anomaly reads; categories `DATA_LEAK`, `PROMPT_INJECTION`, `ORDINARY_WORK`; `ActivityReviewService` and `api/domains/anomalies/reviews.py`; `ToolCallService.tool_calls_for_review`, `ConversationService.messages_for_review`; `classification.mask_secrets` and `read_classification`; the `activity-review` Deployment (chart 0.21.0) and Compose service.
- Follow-up: blocking before a tool call runs; a platform key for the review's spend; reviewing scheduled tasks and approvals.

### 2026-11-27 — AF-465

- Delivered: Owners and Admins acknowledge and resolve flagged activity, each with an optional note, a resolution saying whether it was expected or a problem; each item shows who did it, when, and the notes. An Organization-wide Unusual activity page lists every Agent's items, starting with what needs review, filtered by status, severity and Agent. An item classified `CRITICAL` and not probably fine stops its Agent, which can't start until an Owner or Admin resolves the critical activity and releases it; the alert email says so. Same for Hermes and OpenClaw.
- Changed: `agent_anomaly` review columns and `ix_agent_anomaly_organization_started` (migration `fb090be5dbcb`); `agent.quarantined_at` and `quarantined_by_anomaly_id` (migration `0e7a4c9bfd8d`); routes `…/anomalies/{id}/acknowledge`, `…/resolve`, `GET /organizations/{id}/anomalies` and `…/quarantine/release`; audit Events `agent.anomaly.acknowledged`, `agent.anomaly.resolved`, `agent.quarantined`, `agent.quarantine_released`; `AnomalyQuarantineHandler` on `agent.anomaly.flagged`; `AgentService.quarantine`, `release_quarantine` and `live_agent_names`; `Agent.held` for the start refusal, the Bot skip and the stop path; `AgentQuarantined` (`409` `AGENT_QUARANTINED`).
- Follow-up: feed `resolution_outcome` into the baseline (leave out `PROBLEM`); quarantine on unclassified over-cap activity if wanted.

### 2026-11-25 — AF-464

- Delivered: Owners and Admins (whoever `anomaly.read` reaches) are emailed when a check newly flags activity worth a look for one of their Agents: classified `MEDIUM` or above and not probably fine, or not classified. One email per recipient per check, naming the Agent, what was flagged and how it was classified, with a link to the Unusual activity tab. Ongoing activity does not alert again. Owners and Admins can turn the emails off in Settings → Unusual activity while keeping detection on; they are on by default.
- Changed: the Event `agent.anomaly.flagged`, recorded in the check's transaction and enqueued after classification, and its handler `AnomalyAlertEmailHandler`; table `anomaly_alert_email_receipt` (migration `2180817c8927`); `CheckWrites.record_flagged`; `OrganizationLookupService.recipients_with_permission`; `AgentService.agent_name`; `EmailService.send_anomaly_alert_email` and its template; column `organization_anomaly_settings.alerts_enabled` (migration `4010f1f2d1f1`), columns `agent_anomaly.classification_attempted_at` (migration `6ca28643a235`) and `agent_anomaly.check_id` (migration `ccf1daffb6a9`), which the Event names instead of each Anomaly, `alerts_enabled` on `/anomaly-detection` (whose `PUT` now takes either field), and the audit Event `organization.anomaly_alerts.changed`.
- Follow-up: AF-465 can reuse the Event to quarantine on `CRITICAL`. An alert waits until its check has finished trying to classify what it flagged, not for a fixed time.

### 2026-11-24 — AF-459

- Delivered: each Anomaly that starts in a check is classified once by the platform decision model, in one call per Agent billed to its own LiteLLM key, and the Unusual activity tab shows its kind, severity and "Probably fine" when the model thinks it is likely ordinary. A failed call (including a spent limit) leaves it as the statistics flagged it, with no retry.
- Changed: `agent_anomaly` classification fields are now filled (no migration); `GET /anomalies` returns `classification`; `CheckWrites.open_or_update` and `record_first_use` return the started Anomaly's id; `AgentService.agent_role` and `ConversationService.recent_inbound_texts` for background reads. What reaches the provider: derived features, never a destination's host, plus the Agent's role and its latest inbound messages after cleaning, which also removes every held-back destination host (after whole links, emails and secrets, so it cannot split one) and IP addresses, and cleans at most 1,200 characters per message in linear time (see the feature doc).
- Follow-up: alerts (AF-464) can rely on `classification_category` and `classification_severity`, and must treat `STATISTICS_ONLY` as "not classified" rather than "harmless".

### 2026-11-23 — AF-453 — [#387](https://github.com/aai-labs/agent-barn/pull/387)

- Delivered: Agents of an Organization that opts in are checked every 15 minutes, and what is unusual for each is recorded as an Anomaly and shown on its Unusual activity tab. Nothing is alerted or stopped.
- Changed: tables `organization_anomaly_settings`, `agent_anomaly_override`, `agent_anomaly`, `agent_activity_seen` and `agent_anomaly_state` (migration `92996d692c89`); the Permissions `anomaly.read` and `anomaly.manage`; two audit Events; the `/anomaly-detection`, `/anomalies`, `/normal-behaviour` and `/anomaly-override` routes; the `anomaly-checks` CronJob and Compose service; the Settings section and the Agent tab.
- Follow-up: classification can fill the `classification_*` fields on `agent_anomaly` without reshaping the table. What it sends to a model provider must be derived features, not these records.
