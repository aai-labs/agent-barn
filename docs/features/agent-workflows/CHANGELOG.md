# AF-387 Agent workflows — change log

Status: Active
Epic: [AF-387](https://aai-labs.atlassian.net/browse/AF-387)
Related context: [Feature specification](../agent-workflows.md), [live architecture](https://aai-labs.atlassian.net/wiki/spaces/AF/pages/3067248652), [RBAC](../rbac/IMPLEMENTATION-BRIEF.md)

## Current state

- Delivered base: this worktree started at local staging `a9e42ebe9`, including AF-389 and AF-415 (PRs [#326](https://github.com/aai-labs/agent-barn/pull/326) and [#328](https://github.com/aai-labs/agent-barn/pull/328)), and is rebased onto staging `57bbefd0f`, including AF-384 file sync. Existing publication, checkpoint references and run/step attachments are retained.
- [PR #346](https://github.com/aai-labs/agent-barn/pull/346): typed file inputs pin existing/uploaded Agent files; handoff retrieves verified bytes; Agent-chosen deliverables follow output descriptions. Step/final files use uniform cards, and a separate All artifacts view collects publications across the run. Failed/expired attempts block; durable trigger receipts prevent same-attempt replay after restart.
- Verification: complete API suite **6,578 passed**, complete UI suite **1,053 passed / 5 skipped**, Kubernetes client **19 passed**, Hermes/OpenClaw runtime suites **16 / 12 passed**, both artifact byte workflows and the persistent deployment/browser contract passed. Quality, migration/chart/monitoring checks and API/production UI builds passed. [Artifact evidence](../agent-artifacts/EVIDENCE.md#pr-preparation-and-complete-verification--2026-10-29) records the final results, harness corrections, screenshot provenance and live-acceptance limits.
- [PR #365](https://github.com/aai-labs/agent-barn/pull/365) (AF-390, merged into staging): Hermes step commands are approved live or after the session parks; late decisions resume the step's own session. Checked on local k3d with a real Hermes Agent (live approve, park and late approve).
- In transition: [PR #367](https://github.com/aai-labs/agent-barn/pull/367) (AF-439, API slice) moves workflows to the Organization and removes the `/agents/{agent_id}/…` workflow routes, and [PR #368](https://github.com/aai-labs/agent-barn/pull/368) (UI slice) moves the screens to the Organization routes. Neither works without the other; both must reach staging together through the `AF-439-organization-workflows` integration branch.
- In review: Approval steps (API and UI) on branch `workflow-approval-steps`, on staging after AF-439 ([PR #366](https://github.com/aai-labs/agent-barn/pull/366)). Its migration follows staging's head `0a07b0b57b62`.
- In transition: managing workflows from Agents is complete on the `integration/workflows-from-agents` integration branch and reaches staging as one piece: Slack Links ([AF-498](https://aai-labs.atlassian.net/browse/AF-498), [PR #433](https://github.com/aai-labs/agent-barn/pull/433)), workflows through an Agent ([AF-470](https://aai-labs.atlassian.net/browse/AF-470), [PR #431](https://github.com/aai-labs/agent-barn/pull/431)), approval requests in Slack ([AF-487](https://aai-labs.atlassian.net/browse/AF-487), [PR #432](https://github.com/aai-labs/agent-barn/pull/432)) and Workflow Proposals ([AF-504](https://aai-labs.atlassian.net/browse/AF-504), [PR #445](https://github.com/aai-labs/agent-barn/pull/445)). Migration `52b9adb39b9c` joins its head `0278405162d2` with staging's `c4e81d07a6f3`.
- Delivered: OpenClaw step commands are approved like Hermes ones ([AF-604](https://aai-labs.atlassian.net/browse/AF-604)), and cancelling stops an OpenClaw turn.
- Next: out-of-app approval notifications ([AF-393](https://aai-labs.atlassian.net/browse/AF-393)). Future reviews must pin exact IDs/checksums independently of bearer URL lifetime.
- Blockers: live model/session execution on both runtimes and run-read-policy acceptance remain open. Deployment/provisioning is separate operational work. Explicit recovery/reconciliation is not exposed by this slice.

## Changes

### 2026-12-29 — AF-504 — One card per proposal

- Fixed: a proposal showed as two identical cards in Web Chat when the Agent repeated the link Agent Barn had just posted. Web Chat now shows [each proposal's card once](../agent-workflows.md#cards-in-web-chat) in a conversation.
- Changed: the Agents' workflow instructions and the `agentbarn_workflow` tool description of both plugins say not to repeat a proposal's link. Running Agents get them at their next restart. No migration.
- Verification: the Web Chat workflow card Playwright spec, with a case that showed two cards before the fix; the command and plugin unit tests.

### 2026-12-09 — Slack Links by asking the Agent

- Delivered: a Slack user [links their Slack account](../slack-links.md#linking-from-slack) by asking an Agent in Slack; its tool's new `link` action has Agent Barn send them the one-time link once Slack shows they asked there. New Slack app manifests no longer declare `/agentbarn` or the `commands` scope, since every Agent's app declaring it made each install take the command from the last one. Why: [ADR](../../adr/2026-12-09-slack-users-link-by-asking-the-agent.md).
- Changed: new Agent route `POST /ingest/v1/agents/{agent_id}/slack-links/asks` replaces `…/slack-links/requests`; `agentbarn-workflow link-slack` takes no `--user` and uses the Slack turn's conversation; the Hermes and OpenClaw `agentbarn-workflows` plugins gain `link` and no longer register `/agentbarn` (OpenClaw's Slack channel drops `commands.native`); the account page, the confirm page and refusal messages say to ask the Agent. `agentbarn-workflow` reports a chat grant refusal as Agent Barn words it, no longer adding "ask in Web Chat or Slack" to one that already says to offer a link; the refusals for a conversation with no Member now say where to ask instead. No migration and no Slack reinstall; running Agents need a restart. Apps made from an older manifest should have `/agentbarn` and the `commands` scope removed.
- Verification: Slack Link integration tests for the ask, the command and plugin unit tests, and the Slack manifest and Slack Link Playwright specs.

### 2026-12-02 — AF-504 — [PR #445](https://github.com/aai-labs/agent-barn/pull/445)

- Delivered: [Workflow Proposals](../agent-workflows.md#workflow-proposals). Creating a workflow or starting a run from an Agent's chat only proposes it; Agent Barn posts the proposal into the conversation and does it once the Member confirms it themselves, on its Web Chat card or page while signed in, or with a `confirm` reply in Slack that Agent Barn reads. A proposal lapses after 30 minutes, and a newer one in the same conversation replaces it; a replaced proposal's Slack post stops asking for a `confirm`. Why: [ADR](../../adr/2026-12-02-chat-changes-wait-for-the-members-confirmation.md).
- Changed: the Agent's `POST …/workflows` and `POST …/workflow-runs` return a 202 proposal; new Agent routes `GET …/workflow-proposals/{id}` and `POST …/workflow-proposals/{id}/confirmation`, and product routes `GET`, `POST …/confirm` and `POST …/cancel` under `/api/v1/organizations/{organization_id}/workflow-proposals/{id}`. The `agentbarn-workflow` command gains `proposal` and `confirm` and says a lost answer is an unconfirmed proposal; both plugins and the Agents' workflow instructions follow. Web Chat shows proposal cards, and the Workflows page opens `?workflowProposal=`. Migration `0278405162d2` after `cedffd50dc9e` adds `workflow_proposal` and its guard trigger. Running Agents need a restart to get the new command and instructions.
- Verification: new Workflow Proposal and migration integration tests; the Agent workflow route, Slack decision and chat origin migration suites; the command and plugin unit tests; the Web Chat workflow card Playwright spec.

### 2026-12-01 — AF-470 — [PR #431](https://github.com/aai-labs/agent-barn/pull/431)

- Delivered: [workflows from an Agent's chat](../agent-workflows.md#workflows-from-an-agents-chat). An Agent lists, reads and creates workflows and starts and follows runs for the Member it is chatting with in Web Chat or Slack, through a [chat grant](../chat-grants.md); a linked Member decides an Approval step by replying in Slack; run news goes back to the conversation; Web Chat shows workflow and run links as cards. The runtimes answer `/agentbarn link`, and a Slack user is also linked by a verified email match.
- Changed: `POST /ingest/v1/agents/{agent_id}/chat-grants` and the Agent-facing `/ingest/v1/agents/{agent_id}/workflows…` and `…/workflow-runs…` routes; the `agentbarn-workflow` command and the Hermes and OpenClaw `agentbarn-workflows` plugins; the Slack app manifest's slash command and `commands` scope. No grant is issued while a Connection of the Agent's runtime lets anyone talk to it, and a Slack grant goes only to whoever wrote last. Migrations `8f8ee3274532` (`workflow_run_chat_origin`) and `035c4a6f2c07` (`workflow_run_chat_news`), joined to the integration branch's head by `2f13caf07d0d`.
- Follow-up: AF-487 sends approval requests to Slack. [AF-505](https://aai-labs.atlassian.net/browse/AF-505) adds editing workflows through an Agent, and [AF-504](https://aai-labs.atlassian.net/browse/AF-504) a confirmation the server checks before a workflow is created or a run started from chat.

### 2026-12-01 — AF-498 — [PR #433](https://github.com/aai-labs/agent-barn/pull/433)

- Delivered: Slack Links ([feature](../slack-links.md)). Agent Barn sends a one-time link to the Slack user an Agent names, and a signed-in Member who opens it is linked to that Slack user in that workspace. Members list and end their own links on the account page.
- Changed: `POST /ingest/v1/agents/{agent_id}/slack-links/requests`; `GET`, `POST` and `DELETE /api/v1/organizations/{organization_id}/slack-links`; `POST …/slack-links/requests/lookup`. Migration `89c5ac64845c` after staging head `ccf1daffb6a9` adds `slack_link`, `slack_link_request` and `communication_connection.external_workspace_id`.
- Follow-up: AF-470 adds the runtime's `/agentbarn link`, the manifest's slash command and `commands` scope, and linking by email.

### 2026-11-30 — Approval requests for Approval steps and to the run's initiator

- Changed: **Send approval requests** now also messages when a run waits at an Approval step, with a **Review and decide** link; the message never shows the step's instructions or results, and settles on approve, request changes, reject or lapse. Each round sends its own message.
- Added: `approval_notice.recipient`, `slack_user` (as before) or `run_initiator`. The run's initiator is reached through their active Slack Link in the run's Agent's workspace, never by email; without one nothing is sent. The editor's **Send to** chooses between them.
- Changed: the live command card reads "Decide within about N minutes, by <time>, and the step carries on straight away. After that it pauses, and picks up again whenever you decide."
- Migration: `e4b7c2a91d53` after `7d1e5a9c3b20` adds `workflow.approval_notice_recipient` and the notice's `step_approval_id`, `recipient` and `membership_id`.
- Verification: approval notice and both notice migration integration tests, the workflow, run, approval, Approval step, chat news, Slack decision, Slack Link and chat grant suites, the public API contract test, and the workflows and workflow-runs Playwright specs.

### 2026-11-27 — Send approval requests to Slack

- Added: a workflow setting, **Send approval requests** (off by default), that sends one Slack user, chosen by search, a direct message when a step's command needs a decision. The message has a title, the time left and a **Review and approve** link to the run; it never contains the command, and the decision is made on the web.
- Added: `approval_notice` on workflow create, `PATCH` and reads (recipient fields only for those who may change the workflow); `GET /organizations/{organization_id}/slack-workspaces` for the workspaces reached through Agents the caller can update. A newly chosen user is checked on save; turning it on without a user is refused.
- Added: the `workflow.approval_notice` handler on `workflow.run.changed`. Agent Barn posts with the run's own Agent's Slack Connection when its workspace matches, and updates the message as the request is parked, approved, declined or lapses. Slack failures are retried by the outbox without touching the step or a decision; refusals are recorded. No runtime or trigger server change.
- Changed: people who cannot read a run's Agent see why when they open its link, and the approval card names `agent.update` for those who cannot decide.
- Migration: `cb14de9a231b` after `463f987cd60d` adds the workflow's `approval_notice_*` columns and `workflow_approval_notice`.
- Verification: new approval notice and migration integration tests, the workflow, run, approval and Communications suites, and the workflows and workflow-runs Playwright specs.

### 2026-11-19 — Workflows on for every installation

- Removed: the Platform workflow authoring setting (**Platform Settings → Workflows**, `GET/PUT /api/v1/platform/settings/workflows`) and every check of it. Creating, saving, changing the default Agent and archiving no longer return 409 for a disabled installation; the Organization's Tier still decides whether new workflows can be added or run. The Workflows navigation item and an Agent's Workflows tab no longer wait for the capability read.
- Changed: `GET /workflow-capabilities` keeps `authoring`, always true, for clients that read it. `platform.workflow_authoring.changed` is no longer emitted and stays registered for stored events and audit records.
- Migration: `463f987cd60d` after staging head `b3d81c5e9f42` drops `platform_workflow_settings`; its downgrade restores the table with authoring on.
- Verification: workflow, run, Tier and contract API suites, the drop migration test, and the workflows, workflow-runs, navigation and Agent detail Playwright specs.

### 2026-11-18 — Approval steps (UI)

- Added: "Add step:" with Agent and Approval in the editor, and Allowed decisions chips on an Approval step (Approve always on; the API refuses other decisions with 422); the decision in the waiting Approval step's pane, which the run opens on, with Approve, Request changes and Reject; Approval step rounds and earlier results on step detail; the Rejected run state; Approval steps in the approvals inbox and badges.
- Changed: run reads add an Approval step's `instructions` and an Agent step's `earlier_rounds`.
- Verification: Playwright against stubbed routes (editor, approve, request changes over two rounds, reject, Viewer, inbox and badge). Live on local k3d with a Hermes Agent: a three-step workflow authored in the editor ran step 1, waited, ran step 1 again with the reviewer's notes after Request changes (the revised result followed them), was approved and completed step 3 with the approved text; Run again was then rejected and settled as Rejected with no further steps. The live run found that a rejected Approval step read as in progress under Time taken; fixed.

### 2026-11-18 — Approval steps (API)

- Added: an Approval step type. A run reaching one waits as Awaiting Approval until someone with `agent.update` on the run's Agent approves (the run continues), requests changes (the step before runs again in a fresh session with their notes and its previous result, then a new round opens) or rejects (the run settles as `REJECTED`).
- Changed: `POST /workflow-runs/{run_id}/step-approvals/{approval_id}/decision`; run reads add `step_approval`, `step_approvals`, step `type` and `round`; `awaiting_decision` and the badge include waiting Approval steps.
- Migration: `b7e2c41d9a63` after `0a07b0b57b62` adds `workflow_step_approval`, checkpoint rounds and the `REJECTED` state.
- Follow-up: the UI slice. Versions with Approval steps are unreadable by an API without this change.
- Verification: new integration and migration tests, plus the existing workflow, approval, Tier, cross-Organization and API contract suites.

### 2026-11-17 — AF-439 — [PR #368](https://github.com/aai-labs/agent-barn/pull/368) — Organization Workflows page and Agent run history (UI)

- Added: an Organization Workflows page with Runs and Workflows tabs. Creating, editing, duplicating, archiving and starting a workflow happen there in dialogs; starting a run is a dialog with a "Run as" Agent picker that preselects the workflow's default Agent. Workflow cards show the default Agent and the runs the viewer can see.
- Changed: the Agent's Workflows tab shows only that Agent's runs and approvals and links to the Organization page with the Agent preselected. Runs of a deleted Agent are read-only, shown against an archived Agent, and name their files without download controls.
- Changed: a step is only its prompt and an input is one description, which may run over several lines; the stored step name, input label and key follow the first line. Editing a saved input's later lines keeps its label and key.
- Tiers: without the Tier's `workflows` feature, New workflow, Run and Run again are hidden; existing workflows stay editable.
- Review fixes: the Runs tab polls only while a run is queued, running or cancelling; the Active list has a pager; the approvals badge reads up to 100 runs; starting a run refreshes the cards' run counts; the Run dialog tells a Viewer that running needs edit access instead of asking them to start an Agent.
- Limits: the Agent pickers cover the first 50 Agents the page loads, and the approvals badge counts at most 100 runs.
- Verification: Playwright against stubbed routes; counts are in the PR. A reviewer completed a run from the new dialog on a live Hermes Agent.

### 2026-11-12 — AF-439 — [PR #367](https://github.com/aai-labs/agent-barn/pull/367) — Organization-owned workflows run by Agents (API)

- Changed: a workflow belongs to the Organization instead of one Agent, and each run names the Agent that runs it. Any Member reads and creates workflows; the creator and holders of the new Organization Permission `workflow.manage` (Owners and Admins) save versions, change the default Agent and archive. Runs need `agent.update` on their Agent to start, cancel, decide or re-run and `agent.read` to be seen. Decision record: [`2026-11-12-organization-owned-workflows-run-by-agents.md`](../../adr/2026-11-12-organization-owned-workflows-run-by-agents.md).
- API: every workflow route moves to `/organizations/{organization_id}/workflows…` and `/workflow-runs…`; the `/agents/{agent_id}/…` workflow routes are removed. A run is started with `POST /workflow-runs` carrying `workflow_id`, `agent_id` and an optional `title`. New: `PATCH /workflows/{id}` for the default Agent, `created_by_me`/`archived` on the workflow list, `agent_id`/`status` on the run list, and `created_by`, `default_agent_id`, `agent_id`, `agent_name`, `agent_archived` and `title` on reads. Reusing a start identity with a different Agent returns 409. The removal is made without a new major API version because workflows are experimental and not in use (maintainer decision, 2026-11-12).
- Tiers: creating a workflow and starting or re-running a run still need the Tier's `workflows` feature, checked after authorization on the new Organization routes (`403 TIER_FEATURE_UNAVAILABLE`).
- Added: an optional default Agent per workflow (preselects only, grants nothing, hidden from Members who cannot read that Agent) and an optional run title. Runs of a deleted Agent stay readable and read-only, shown against an archived Agent.
- Changed: a step's expected output is part of its goal. `artifact_description` is legacy: new saves fold it into the goal, and versions saved earlier still honour it.
- Follow-up: the UI is not part of this slice and still calls the removed routes. [PR #368](https://github.com/aai-labs/agent-barn/pull/368) adds the Organization Workflows page (Runs and Workflows tabs for creating, editing, duplicating, archiving and starting) and reduces the Agent's Workflows tab to that Agent's runs and approvals.
- Migration: `e4b439a1c7d2` after `3f9f88255e3b`; existing workflows keep their Agent as the default, and their creator is whoever saved the first version while still a Member, else the Organization's Owner, else its earliest Admin, else nobody. Snapshots, attempts, approvals, the runtime routes and the trigger server are unchanged. The downgrade is lossy; see the [specification](../agent-workflows.md#organization-ownership-migration-af-439).
- Deferred: workflow categories, semantic versions and further step types.

### 2026-11-10 — AF-390 — [PR #365](https://github.com/aai-labs/agent-barn/pull/365) — workflow approvals

- Added: Workflow Approval Requests for Hermes steps — live Approve/Decline within 270s on the run page, parking as Awaiting Approval, late decisions that resume the step's own session, decline guidance capped at three per step, and restart/uncertainty handling. Migration `d1a390e7b2c4`; Agent update required for the trigger server.
- UI: approval card leads the run page (live countdown or paused explanation), "Waiting on you" status and amber step marker, per-step decision history and rail chips, a count badge on the Workflows navigation item. The Workflows page now has Runs (approvals inbox plus all of the Agent's runs) and Workflows tabs; the per-workflow Runs tab is removed. API adds `approvals` on run reads and `awaiting_decision` on the run list.
- Review fixes: a failed, blocked or settled run lapses its open approval request in the same transaction, so it leaves the inbox; retention redacts approval commands, hashes and guidance with the rest of a run's content.
- Second review: parked requests survive Agent stops, managed updates and authority changes, and continue once the Agent runs and the initiator and decider still hold `agent.update`. A live decline sends Hermes `deny` and stops the run before resuming, and a continuation fails instead of resuming an empty session (Hermes image patch `resume_require_history`). Only time spent waiting is added back to the step's budget. The window counts from when Hermes raised the request, and a retried report keeps its request in any state, with only the time left. An attempt that expires with a request open now blocks as uncertain rather than parking. Only verbatim commands up to 100,000 characters go to a person. Decide is offered only while a live window is open. Badges and the inbox heading count only requests the viewer may decide. A partial index serves open-request reads. Legacy `/workflows` links keep the Runs tab and page. Added tests for RBAC and custom roles on decisions, and for the migration.
- Scope: OpenClaw approvals split to [AF-444](https://aai-labs.atlassian.net/browse/AF-444); notifying people outside the app that an approval is waiting belongs with [AF-393](https://aai-labs.atlassian.net/browse/AF-393); AF-390 has no second PR.
- Verification: complete API suite 5,888 passed; 1,100 parallel-setup errors and one catalog failure passed on re-run; two Garage port-retry tests fail on staging without this change. The v1 operation inventory adds the decision route. Workflow/artifact browser cases (66) pass. Runtimes are faked over HTTP; no live Hermes session evidence yet.

### 2026-11-03 — AF-430 — review fixes

- Recovery rotates active and parked runs independently; storage status exposes the configured upload limit and workflow inputs offer provisioning.
- Locked provider items are recorded for later retry without blocking the connection cursor. Workflow handoff checks prompt size before retrieval, retrieves files with bounded concurrency and a shared deadline, and clears abandoned temporary inputs at startup.
- Verification: focused PostgreSQL/Garage, sync, runtime and authorization tests pass; recovery-starvation and locked-file regressions were reproduced against the original behavior. Workflow browser tests pass with stubbed API responses. Live provider/model acceptance remains separate.


### 2026-10-30 — AF-387 — staging integration

- Re-runs retain the source version and revalidate and pin its file inputs. Uncertain attempts remain blocked rather than replayed; explicit non-retryable failures settle and release pins.
- Agent result formatting gets one bounded correction turn; local workflow maintenance recovers missed wakeups and expired attempts.


### 2026-10-29 — AF-387 — simplify step authoring

- New steps no longer require separate completion criteria; the editor prompts authors to include success criteria in the step instructions. Existing saved criteria remain visible and are passed to the Agent.
- The last step's output description is the workflow's final output description; authoring no longer asks for a separate final description. Reordering steps changes which output is final.
- The workflow description is optional and labelled accordingly.

### 2026-10-29 — AF-387 — [PR #346](https://github.com/aai-labs/agent-barn/pull/346) — preparation and staging integration

- Committed the integration and rebased without conflicts onto staging `57bbefd0f`.
- AF-384 interaction: temporary pinned inputs now use a hidden workspace directory, following the existing sync exclusions. A regression runs the real sync scanner while each runtime reads materialized input bytes; it failed with the original visible directory and passed for both runtimes after correction. All 60 trigger/sync-helper cases passed.
- Complete verification: all local checks passed, including 6,578 API and 1,053 browser tests (5 browser skips); see the evidence for Kubernetes, runtime, storage, build and chart results.
- Delivery evidence: refreshed fixture screenshots on updated staging are retained under the artifact evidence directory and embedded with commit-pinned image links in the PR description. Full-suite/CI outcomes are recorded in artifact verification evidence; live model/session and OpenClaw quiescence acceptance remain open.

### 2026-10-29 — AF-387 — workflow file presentation refinement (local, uncommitted)

- Grouping follow-up: selected summary/step/collection views now share one continuous bordered panel, with internal file/timing separators and a height covering the navigation rail. Desktop connectors meet that panel's edge; stacked mobile views hide them. All 45 artifact/run browser cases passed; removing the grouping surface reproduced the new border regression, and restoration passed both geometry cases. Larger current-interface fixture captures accompany the change.
- Picker follow-up: replaced the cramped half-width selector/native file chooser with full-width selection/upload actions and a removable selected attachment. Shared file cards now compose the actual shadcn Attachment primitives from the repository's `radix-nova` registry, with upload state and existing download/error behavior. All 43 artifact/run browser cases and UI types/lint passed; the layout regression failed with the old grid and passed after restoration. Refreshed fixture captures cover desktop and mobile.
- Changed: shared icon cards for Agent artifacts and workflow file inputs/outputs; visible checksums removed. Each step/final result shows its output files once. All artifacts navigation below the steps opens the full run publication collection, including unfinished work, with accepted outputs labeled.
- Behavior: removed the local draft's step/final file-format switches and completion gate. Output descriptions guide the Agent's format choice; every generated file must be published to become downloadable. Exact pinning, byte verification and text-only execution are retained.
- Verification: 87 affected API tests, all 74 artifact/workflow browser cases, both deterministic runtime-image byte workflows and API/UI quality/migration checks passed. Refreshed fixture screenshots show the revised presentation in this thread. No live model/session acceptance is claimed.

### 2026-10-28 — AF-387 — workflow/file integration (local, uncommitted)

- Changed: additive schema-v1 file inputs and explicit file output types; transactional input pinning, canonical metadata and shared context bounds; verified byte materialization before runtime execution; accepted step and final output references in run reads and UI.
- Lifecycle: failures and expired/uncertain sessions block automatic replay. PVC-backed trigger receipts prevent resubmitting a previously admitted attempt. Cancellation releases pins on settlement; parked runs retain them. Current access fences workflow reads, publication and completion.
- Compatibility: existing text-only workflows and saved snapshots retain their text behavior; no PostgreSQL migration or release bump. Agent update/restart is required to load the trigger/CLI changes.
- Verification: affected API/browser cases, both deterministic runtime-image byte workflows and quality/migration checks passed; see the linked evidence for counts and limits. No live model, provider messaging, independent review, merge, push, Jira mutation or Confluence update is claimed.

### 2026-10-27 — AF-415 — CI Garage bootstrap

- Changed: deployment initializes private Garage from environment-specific GitHub Secrets before waiting for the release; Kubernetes Secret names are fixed.
- Follow-up: staging rollout requires CI verification; existing PVCs without their RPC Secret require operator recovery.

### 2026-10-26 — AF-389 — run again from a settled run

- Added: `POST /workflow-runs/{id}/re-run` starts a new run of a settled run's own version and inputs, copied by the server (the body carries only a client request identity). Migration `c7d4e2a91b58` adds nullable `workflow_run.rerun_of_run_id`; the API exposes it and a `rerun` allowed action, and the new run's first history entry is `RERUN_STARTED` ("Re-run of run …"). The run page offers **Run again** with confirmation and a link back to the original. See [Run again](../agent-workflows.md#run-again).
- Verification: API integration tests cover the copied version and inputs, a newer saved version, rejected inputs, unsettled and retention-expired sources, retries and identity reuse, a stopped Agent, Viewer and tenant concealment; Playwright covers visibility by state, confirmation, request identity and the marked re-run. Downgrade of the migration was not exercised.

### 2026-10-26 — AF-415 — Artifacts navigation and PR delivery evidence

- Changed: the Agent tab now reads Artifacts and uses the package icon; existing `tab=files` links remain valid. Accessible Agent/run/step labels and the real-browser probe use Artifacts consistently.
- Developer guidance: README now includes the actual uv/Python bootstrap prerequisite, full-stack/native artifact setup, smoke test, maintenance/retry guidance, troubleshooting and focused checks. The artifact contract includes topology and asynchronous provisioning diagrams.
- Evidence: fresh current-interface screenshots include navigation, common file formats, provisioning states, deletion confirmation and per-file errors. PR attachment captions label these fixture renders separately from real storage/runtime/browser verification.
- Verification: all 16 artifact browser tests pass with the visible Artifacts label; the real image/API/persistent-Garage/browser contract passes after the rename (1 test, 26.58 seconds). API/UI quality, migration-head, chart, shell and local link checks pass. This navigation/docs/evidence follow-up was locally verified after independent approval of `ef802873`.
- Evidence storage: screenshots are uploaded directly to the PR description; the repository screenshot evidence directory is removed at the maintainer's request.
- Delivery: existing [AF-415 PR #328](https://github.com/aai-labs/agent-barn/pull/328) is refreshed against staging; no duplicate feature PR, runtime Agent deletion, merge or external deployment is included.

### 2026-10-26 — AF-415 — independent-review cleanup pin correction (local, not pushed)

- Review: the full Personal Codex review of `36096b17` against `origin/staging` at `e207a212` requested changes: a concurrent review pin could commit after cleanup's selection snapshot and still lose its file; current architecture/deployment/workflow guidance also contained superseded claims.
- Fixed: cleanup now rechecks live-owner active references in a fresh statement after acquiring the artifact lock shared with pin acquisition, before transitioning to DELETING. Deleted-owner reclamation remains deliberate. A deterministic real PostgreSQL/Garage race regression fails on the prior implementation and passes after the fix, asserting both references and bytes.
- Documentation: corrected API/maintenance management authority, deployment Secret comments, delivered run/step attachments and AF-389's merged status while retaining its open acceptance gaps.
- Verification: the new real PostgreSQL/Garage race contract first failed on the old code, then passed both live/deleted-owner cases. All 89 affected storage/workflow tests, API quality, migration-head, artifact/workflow chart and whitespace checks pass. Independent recheck of `ef802873` returned Approve: F1/F2 resolved, no new Critical/Required findings. It independently passed 89 affected tests, both race cases, the guard-removal mutation and quality/migration/chart checks. The recheck extends the original full review rather than repeating all 124 files; no push, merge or external deployment.

### 2026-10-26 — AF-415 — delete action in Agent Files (local, not pushed)

- Delivered: users with `agent.update` can delete files through a trash action and the shared confirmation dialog. Successful deletion refreshes artifact lists; failures remain in the dialog, and pinned files remain protected by the existing API. Read-only users see no delete controls.
- Verification: 16 artifact browser cases pass, including confirmation/cancel, successful removal, pin conflicts/retry and permission loss. Three real API/Garage checks cover pins, read-only credentials and tenant boundaries. UI types/lint and whitespace pass. No storage/API contract, migration or retained developer file was changed.

### 2026-10-26 — AF-415 — file-list icons and row layout (local, not pushed)

- Changed: file rows show format icons for common documents, spreadsheets, images, archives, code, audio/video and presentations, with a generic fallback. Compact metadata and a quieter checksum line accompany download icons and per-file link-request progress. Small-screen controls retain accessible filenames.
- Verification: UI types/lint and all 12 artifact browser tests pass. The format/fallback fixture also covers a known extension with generic MIME metadata. Actual rendered fixture screenshots are captured; no API or storage contract changed.
- Delivery: earlier provisioning, infinite-list and diagnostic work was committed as `d0ab467f`; the file-list presentation follow-up was committed as `73daa0dc`. Neither commit has been pushed.

### 2026-10-26 — AF-415 — file-specific diagnostics and infinite Files (local, not pushed)

- UI: provisioning states now follow the centered, dashed empty-card treatment used by Conversations, with state icons, progress and actions. Per-file failures use the shared icon alert card. UI types/lint and all 11 artifact browser cases pass after this presentation revision.
- Changed: the Files UI uses infinite queries and scroll loading in 20-file pages, retaining earlier files during load-more failures. The API uses creation time plus ID ordering for timestamp ties.
- Fixed: previous shared-layout files now receive an explicit authenticated 409 requiring migration or re-upload, instead of falsely reporting general storage unavailability. Current-layout credential failures have a separate safe 503 explanation. Errors appear beside the affected file; current files continue downloading. No legacy bytes or metadata were migrated or deleted.
- Verification: 46 focused API tests plus 2 additional diagnostic/pagination tests, 11 browser cases and API/UI quality checks pass. The running local service confirms the reported file is in the former layout and a current 157-byte file still downloads with matching checksum. Actual-render fixture screenshots are captured; [exact evidence](../agent-artifacts/EVIDENCE.md#file-specific-download-errors-and-infinite-files--2026-10-26-local-not-pushed) separates fixture UI from real storage.

### 2026-10-26 — AF-415 — asynchronous provisioning with Files feedback (local, not pushed)

- Changed: maintainer requested nonblocking Agent creation and explicit provisioning for existing Agents. Creation now atomically commits PENDING storage intent, returns 201, then starts post-response work. The existing maintenance worker recovers durable requests; no discovery scanner or separate provisioner is introduced.
- API/UI: status reads use current `agent.read`; Provision/retry uses `agent.update`, returns 202 and reuses the same key identity. Files displays not provisioned, provisioning, failure/retry and ready states, polling active requests. Provider failure preserves text-only Agent operation.
- Operations: Compose maintenance runs every ten seconds; enabled Kubernetes maintenance recovers requests every ten minutes. No migration is required; existing journal states and encrypted credentials are reused. Verification: 51 focused API/storage/configuration/inventory tests, 14 final creation/scoped-role tests, 287 broader Agent/OpenRouter tests, 8 browser cases, both runtime CLI contracts and the real runtime/persistent-Garage/browser contract pass. The real HTTP/mutation checks prove creation returns before provider completion. Quality/migration/chart checks pass; [exact evidence](../agent-artifacts/EVIDENCE.md#asynchronous-provisioning-and-files-feedback--2026-10-26-local-not-pushed) distinguishes actual storage from mocked UI. Prior synchronous tests/reviews are historical evidence only; independent review and AF-389 live gaps remain.

### 2026-10-26 — AF-415 — synchronous API storage preparation (local, not pushed)

- Changed: maintainer requested removal of the isolated provisioner. Agent creation now invokes the internal artifact service directly, commits a durable reservation before provider I/O, verifies private bucket/key scope, and atomically commits Agent/access/events only for a READY unexpired reservation. Configured-storage failure returns retryable 503; deliberate storage disablement preserves text-only operation.
- Operations: removed the provisioner Deployment/Compose service and Agent-discovery scan. API and existing artifact-purge receive private Garage management authority. Purge handles expired abandoned reservations and deleted-owner reclamation. Native development loads a generated loopback management endpoint; other application workloads and Agents receive no management/data secrets.
- Verification: 303 Agent/create/persistence/OpenRouter tests and 39 storage/configuration tests pass, plus the 9-case creation rerun, 2 real-image CLI contracts, authenticated Chromium/persistent-storage contract and native-management persistence regression. API quality, migration-head and artifact/workflow chart checks pass; the deadline mutation is caught. Exact results and harness failures are in [artifact evidence](../agent-artifacts/EVIDENCE.md#direct-api-provisioning--2026-10-26-local-not-pushed). Local API/cleanup were refreshed and the retired worker removed; app health is 200. Earlier independent reviews do not cover this revision. No push, merge or external deployment.

### 2026-10-26 — AF-415 — rebase onto fetched staging

- Checkpoint: committed the storage revision before rebasing. Rebased onto fetched `origin/staging` at `e207a212`, including Agent Sizes and the AF-389 merge. Preserved both builders' fixed init-container resources, Agent-size and artifact API inventory entries, and both domains' cleanup/history.
- Schema: retained the earlier artifact merge revision and added no-op merge `fac0030afc38`, joining staging's `8b2e4f61c9d3` with artifact head `a4152d0e1f32`. No schema/data operations are introduced by the merge itself.
- Verification: 255 affected artifact/builder/inventory/Agent-size tests and 16 size-migration/resource tests pass. Both real-image CLI tests and authenticated browser/storage deployment contract pass; API/UI static checks, migration-head and artifact/workflow chart contracts pass. Local migrations are applied and app health is 200.
- Delivery: local commits only; no remote force-push, PR retarget, merge or external deployment. Independent review of the current storage architecture remains outstanding; inherited AF-389 acceptance limitations are not resolved by the rebase.

### 2026-10-26 — AF-415 — fixed Agent-derived bucket names (local, not pushed)

- Simplified: removed `ARTIFACT_S3_BUCKET_PREFIX` from configuration, bootstrap state generation, application settings and tests. Names are always `agent-artifacts-<agent UUID hex>`; key-local aliases need no installation namespace setting. The existing endpoint determines whether storage is configured, without adding a replacement toggle.
- Preserved: each Agent still owns a distinct actual provider bucket and scoped data key; exact owner/bucket validation, retry journals and provider-ID isolation remain intact. No existing-file migration is introduced.

### 2026-10-26 — AF-415 — deployment review simplifications (local, not pushed)

- Changed: the provisioner Deployment always runs; removed `ARTIFACT_PROVISIONER_ENABLED` and its chart gate. Signing uses the fixed `garage` region, with no `ARTIFACT_S3_REGION` configuration or override. These supersede the earlier configurable-region note.
- Simplified: removed the optional `GARAGE_RPC_SECRET_NAME` deployment variable. The actual `garage-rpc` Secret remains mandatory for Garage RPC/node/CLI authentication and holds the separate private admin token.
- Corrected: Kubernetes loads the admin token via a Secret-backed `GARAGE_ADMIN_TOKEN` environment reference, like the RPC secret. Garage rejects projected files with either world/group read permission, including `0440`; its strict check is not disabled. Local Compose retains its private `0600` file. The corrected three-node quorum/PVC contract passes in 254.69 seconds. Final focused verification passes 176 tests; API/static/migration/chart checks pass.

### 2026-10-26 — AF-415 — per-Agent buckets and isolated provisioning (local, not pushed)

- Changed: each Agent gets a distinct private provider bucket and read/write data key. The ordinary API and file-purge worker resolve the exact owner/bucket key from encrypted PostgreSQL metadata; neither receives a shared data key or provisioning token. Agent runtimes remain credential-free at the storage layer.
- Boundary: the maintainer approved a separate privileged provisioner. Its dedicated process and private admin endpoint own bucket/key creation and deleted-owner reclamation. Durable intent precedes provider I/O; uncertain creation/revocation responses retry the same identities. Cleanup retains data keys until every artifact is purged.
- Schema/configuration: `a4152d0e1f32` adds the durable bucket/key journal and guarded downgrade. `ARTIFACT_S3_BUCKET_PREFIX` replaces the shared bucket/credential configuration. Compose/Helm/CI isolate the dedicated control-plane Secret. Existing file migration/legacy access is deliberately out of scope at the maintainer's request; old local buckets/volumes are not deleted.
- Verification: real-Garage isolation, uncertain-response, owner-deletion and migration regressions pass; both runtime CLI image contracts and the authenticated browser/private-storage contract pass. A test-only shared-provider-bucket mutation was caught. Exact totals and limitations are in [evidence](../agent-artifacts/EVIDENCE.md).
- Local operations: the additive schema is applied and the provisioner/API/purge are refreshed. One local Agent bucket is READY; app health is 200. No external provisioning, deployment, push or merge occurred. Earlier independent approval does not cover this revision.

### 2026-10-26 — AF-415 — single domain router and runtime URL (local, not pushed)

- Changed: `subapi.include_router(agent_artifacts_router)` mounts a real composed APIRouter; the domain includes management, bearer-download and runtime children. The former mounting helper is removed.
- Changed: runtime base URL is `/api/v1/agent-artifacts/runtime`; defaults, Helm/Compose wiring and runtime/integration callers move together. The old root path is removed. Runtime routes retain Agent-only credentials and remain excluded from the public user API schema.
- Operational impact: update explicit `ARTIFACT_RUNTIME_BASE_URL` overrides and update/restart existing Agents. This wire change supersedes the routing-helper arrangement covered by the earlier independent review.
- Configuration: the default S3 signing region is now `garage`; alternate providers require an explicit region override.
- Pending: bucket-per-Agent storage and per-bucket data credentials are approved direction but not implemented by this routing change. Automatic provisioning still requires separately scoped administrative authority; its boundary must be settled before credential changes.

### 2026-10-26 — AF-415 — domain-owned artifact route composition (local, not pushed)

- Changed: app composition calls one `mount_agent_artifacts` entry point; the artifact domain mounts its management, bearer-download and runtime routers internally.
- Preserved: product URLs/OpenAPI inventory, the root `/artifact-runtime/v1` machine protocol, and each surface's authentication boundary.
- Review: independent Sol medium/full-access review approved the implementation with no required findings; optional follow-ups removed a stale SSH claim and added an actual ASGI disconnect cleanup regression. The focused suite passes 55 tests and API quality checks pass; inherited live acceptance gaps remain unchanged.

### 2026-10-26 — AF-415 — natural file-delivery instructions (local, not pushed)

- Changed: shared Hermes/OpenClaw instructions treat ordinary file/export requests as requests to create and publish the finished deliverable, with a user-facing download link; users need not mention the artifact CLI. Existing-file delivery renews the link instead of duplicating bytes.
- Preserved: explicit keep-local requests, text/code-only replies, scratch-file exclusion, honest failure reporting, exact workflow references and existing tool/messaging approvals.
- Verification boundary: generated runtime configuration tests check delivery policy and storage-disabled omission; live natural-language tool selection still needs a restarted Agent and a fresh conversation on each runtime.

### 2026-10-26 — AF-415 — maintainer review corrections (local, not pushed)

- Changed: app byte route is `/api/v1/agent-artifacts/...`; the provider-neutral storage contract retains the `ArtifactStorage` name.
- Changed: Garage is an unconditional Helmfile release in every deployment workflow, with no `GARAGE_ENABLED` variable. Bootstrap remains an explicit operator prerequisite; private ingress settings are unchanged.
- Documentation: removed setup-specific SSH instructions; clarified that `GARAGE_S3_PORT` is an optional loopback operator/native-development override, not a download or Agent requirement.

### 2026-10-26 — AF-415 — private storage behind app byte downloads (local, not pushed)

- Changed: app-facing download URLs and bounded API byte streaming replace direct storage URLs. Storage adapters retain provider signing, signature validation and expiry; the app treats download authority as opaque and adds no token issuer. The external app route is independent of the byte-store provider.
- Preserved: private buckets, permission-checked issuance, bearer sharing, retention and workflow/checkpoint identity. Runtime retrieval uses its reachable app origin. Garage is loopback/private-service only; application Helmfile no longer creates a storage ingress or needs a separate storage hostname/TLS Secret.
- Verification: real Garage regressions exercise same-app downloads, missing/tampered/expired provider authority, target substitution and actual streamed bytes. Operations guidance covers private storage connectivity, existing saved endpoints, logging, streaming and rollback. This replaces the unpushed separate public-storage endpoint workaround.

### 2026-10-24 — AF-415 — update prerequisite base and full verification

- Updated: integrated current prerequisite head `37901c38`, preserving incoming billing/staging work and the removal of the workflow active-run cap. Resolved shared test cleanup and epic-history conflicts by retaining both domains.
- Schema: no-op merge revision `a4151c9d0e21` joins artifact head `a4150b8c9d10` and updated prerequisite head `b9e32d74a610`. Artifact publication, ownership and guarded rollback contracts remain unchanged.
- Verification: final combined-source checks pass: 5,841 API tests, 984 browser cases with five existing Gmail OAuth skips, 29 runtime/deployment contracts and 58 focused migration/artifact/workflow cases; static checks, monitoring and builds pass. Unchanged Kubernetes/three-node storage checks retain their passing evidence. Earlier failed samples and independent-review limits remain explicit in the artifact evidence.
- Delivery: the maintainer authorized pushing after verification; this updates draft PR #328 against its existing feature-branch base. No PR merge or deployment is authorized.

### 2026-10-23 — AF-415 — main-stack review corrections (local, not pushed)

- Fixed: root Compose parses before private Garage setup, restoring native db/redis commands and shutdown for existing users. Required Garage bind sources still fail when unconfigured; bootstrap refreshes only public saved settings in the application `.env`.
- Fixed: unconfigured Compose uses separate sentinel paths/volume names, so a failed bare start cannot allocate volumes that block first-time bootstrap. Operators may remove leftover empty sentinel volumes after setup.
- Fixed: backup/status queries select Garage alone, so another running app service cannot trigger a backup or restart an intentionally stopped Garage. The adoption fixture uses a unique project name.
- Verification: review regressions reproduced and isolated mutations caught; the final 13-case configuration/storage/recovery suite passes, including missing/stopped containers and actual failed-pre-bootstrap recovery. Opus round 11 independently approved with no Required findings and passed its nine-case subset; exact evidence and limits are recorded in the artifact evidence. No push, merge or deployment.

### 2026-10-23 — AF-415 — required main-stack storage (local, not pushed)

- Changed: Garage and artifact-purge run in the main Compose project without a profile. Normal startup prepares private credentials and bootstraps Garage before API startup; API/purge depend on storage health.
- Compatibility: adopting the earlier standalone local store preserves its exact volumes, keys, node identity and endpoint. Storage-only stop/failed-initialization cleanup targets Garage without stopping the application database.
- Verification: nine focused configuration/persistence/recovery cases pass, including actual S3-byte adoption through root Compose; disabling adoption fails its project assertion. Python types/lint, shell syntax and artifact/workflow chart checks pass. The new Opus review attempt was rate-limited; earlier approvals cover their reviewed revisions.
- Delivery: local verification is recorded in the artifact evidence. No push, merge or external deployment.

### 2026-10-23 — AF-415 — persistent storage infrastructure (local, not pushed)

- Added: persistent worktree-isolated Garage Compose service, private one-time bootstrap, API/native-development wiring, scheduled local purge, consistent backup and fresh-volume restore.
- Deployment: namespace-scoped three-node Garage chart, separate RPC/application Secrets, non-root pods, PVCs, distinct-node scheduling, private networking and optional TLS; explicit idempotent layout/bucket bootstrap plus opt-in Helmfile/CI variables. No external installation deployment.
- Verification: eight focused storage/configuration cases; both runtime-image CLIs and real authenticated Agent Files downloads after Garage replacement; two final fresh three-node samples pass quorum reads/writes, changed-pod-IP recovery and live RPC-address checks. Earlier failures and exact evidence remain in the artifact evidence, without a production HA claim.
- Hardened after review: Traefik defaults/private networking, recoverable initial setup/restore, lost-volume and node-identity guards, stdin-only key import, saved settings protected from shell defaults, private state/backup paths and restored deployment/rollback guidance. Stable per-replica RPC Services preserve recovery across pod IP changes.
- Delivery: infrastructure changes remain local for agreement before any push. AF-389 retry/stop/runtime acceptance and AF-390 approval integration remain separate dependencies.

### 2026-10-23 — AF-415 — local independent-review corrections (not pushed)

- Fixed: completion credentials stay out of prompts/CLI arguments; runtime identity plus an owning-Agent attempt fence authorizes file publication. S3 I/O holds only the file lock; finalization reacquires run then file locks and fences intervening cancellation/deletion.
- Concurrency: overlapping publication/finalization uses nonblocking file locks; lock contention returns retryable 409 without failing another upload. The owning Agent trust boundary is explicit; there is no per-session isolation claim.
- Bounded: 16 staged/READY files per attempt and 16,000 bytes of file references per run. Unsafe purge targets record attempts/backoff, and pin release preserves deletion retry timing.
- Updated: RBAC runtime/background exceptions, attempt provenance, settled-run file polling, HTTP-only links, input validation and storage-disabled prompt behavior. Regression evidence and follow-up review are recorded with the artifact evidence.
- Review: Opus 5.5 approved the final local working tree with no Required findings; its 15 review regressions passed against PostgreSQL/Garage. The proposed whole-Agent trust boundary still awaits maintainer agreement.
- Delivery: these corrections remain local pending the maintainer's explicit agreement to push; PR #328 still contains the earlier revision.

### 2026-10-22 — AF-415 — [PR #328](https://github.com/aai-labs/agent-barn/pull/328) — shared Agent artifacts and file sharing

- Changed: Additive artifact/reference schema, private Garage-compatible S3 adapter, credential-derived runtime identity and current attempt/initiator fences. Published bytes are immutable and verified before READY.
- Delivered: one scoped CLI on both runtimes, ordinary chat publication, fresh signed links, Agent Files and workflow downloads alongside text results; active run pins and 30-day retention after release; deletion journals survive aggregate hard deletion.
- Operations: storage remains optional for text-only work. Documented service-only bucket access, limits, URL bearer semantics, migration/guarded rollback, recovery and bounded purge CronJob. No production provisioning, merge or deployment.
- Verification: see [evidence](../agent-artifacts/EVIDENCE.md), which distinguishes disposable real storage/runtime contracts from intercepted UI tests and unperformed live messaging/deployment acceptance.

### 2026-10-22 — AF-389 — update from latest staging

- Updated: Merged `origin/staging` at `d2cfca47` without text conflicts. Added no-op merge revision `b9e32d74a610` to join workflow head `f8740a67b788` with staging head `3bbf2465b9cb`; no data or schema operations are introduced.
- Verification: All 102 workflow run/authoring and trigger-server tests pass after repairing the migration graph. `make check-api`, `make check-migrations`, `make check-workflows` (Helm 3.19.0), and `git diff --check` pass. No new live Agent or browser run is claimed.

### 2026-10-22 — AF-389 — remove the workflow concurrency cap

- Changed: Removed the separate two-active-runs admission cap and its policy constant. Multiple runs of one or several workflows can start as sessions in the owning Agent; transactional start serialization and authorization remain in place.
- Documentation: Updated the feature contract and operations guidance; removed obsolete capacity tests in favor of acceptance beyond the former cap.
- Verification: Both updated acceptance tests failed against the original cap with HTTP 409. After removal, all 79 workflow run/authoring integration tests pass, along with `make check-api` and `git diff --check`.

### 2026-10-22 — AF-389 — synchronize the public Agent API guide

- Corrected: The developer guide now describes steps as sessions in the owning Agent, inheriting its current configuration. Removed stale reasoning-only rejection and runtime-image pinning claims. Clarified current permissions, attention-blocked runs, unavailable approval/resume operations and best-effort cancellation.
- Limits: Documented that failed/expired unfinished steps can currently retry automatically, dispatch deduplication does not guarantee exactly-once external effects, and the agreed uncertain-effect handling remains unimplemented. This documentation change does not change runtime behavior.
- Verification: Compared the guide with the start/read/cancel services, runtime dispatch, DTOs and controller; checked Markdown structure and whitespace. No application tests were rerun for this prose-only correction.

### 2026-10-21 — AF-389 — PR preparation against latest staging

- Updated: Merged `origin/staging` at `58fcf60d` without conflicts, retaining the Teams identity, Hindsight hook permissions and navigation fixes. WF01 is already included in staging.
- Evidence: Captured [seven current UI screenshots](evidence/af-389/README.md) for explicit start, progress, cancellation, final and per-step text results, and mobile. These use synthetic browser fixtures and do not claim a new live Agent run.
- Verification: 219 workflow, trigger-server and merged Communications API tests and 76 workflow/navigation browser checks (including screenshot capture) pass after integration. API lint/format/types, UI types/lint, single migration-head validation and `make check-workflows` (default/custom kubeconfig Secret renders with Helm 3.19.0) pass. Full API/browser suites and live OpenClaw execution were not repeated.

### 2026-10-21 — AF-389 — address Opus review

- Fixed: The Helm worker now receives the same operator kubeconfig Secret and release namespace as the API and maintenance job. `make check-workflows` verifies both default and custom Secret renders; the testing guide replaces its removed fresh-Job suite command with this check.
- Capacity: Admission serializes per Agent across definitions and allows two queued/running/cancelling runs per Agent. Paused/blocked runs do not occupy capacity or block other Agents/Organizations.
- Runtime/UI: Structured replies are decoded independently of surrounding braces so explicit failed criteria remain failures. Hermes cancellation uses the original session key and honours cancellation received during start. Parked runs stop polling but still refresh on focus or mutation.
- Verification: Capacity isolation, parked-state capacity, structured-failure parsing, session-header and rendered worker assertions reproduce their original failures. Restoring parked-run polling makes all four new browser polling regressions fail. The fixed slice passes 106 workflow/trigger-server API tests, 53 workflow browser tests, API/UI lint/types, migration-head validation and default/custom-Secret Helm 3.19.0 renders (`make check-workflows`, using the local Helm image without networking). No live Agent execution or deployment was performed for these fixes.

### 2026-10-21 — AF-389 — redesign the result navigation card

- Changed: Result ready uses an icon, a View final summary subtitle and a chevron to identify it as navigation, with an accent background when selected. The selected-card connector and completion banner/content panel are retained. The panel heading is Run completed, without repeating Result ready. Active runs keep Run overview with a View run progress subtitle.
- Verified: All 16 workflow-run browser scenarios, UI type checks and lint pass, including final-summary navigation and the restored completion heading.

### 2026-10-20 — AF-389 — repair workflow worker wakeups

- Navigation: Workflow tabs now use `workflowView` in the URL, with `workflowRunPage` preserving run-list pagination. Reload and browser-history navigation restore the view. Breadcrumbs retain the workflow name, Runs returns to that workflow’s list, and the focused layout stays stable across workflow views.
- UI: Selecting a step in the rail opens its details in the main panel. On desktop, a subtle line and accent dot connect the selected navigation card to the panel. Result ready (Run overview before success) is the default and remains selectable. A compact Time taken card replaces Run activity, showing completed-step and total elapsed times from persisted timestamps, including waiting and retries. Unfinished steps show status rather than invented durations. Step-rail connectors align between adjacent markers.
- Copy: new start-history records use “Run started using version N”; the historical event API retains this wording; the run screen displays timing instead of event history.

- Fixed: starts, cancellation, results, failures and controller transitions now enqueue their committed wakeups immediately. Previously events remained pending in PostgreSQL, leaving local runs queued without a recovery pass.
- Verified: a regression reproduces the missing start enqueue and drives both steps through the real event processor without calling maintenance. Cancellation, failed-session retry and broker-outage recovery coverage also pass (95 focused tests total). The existing local Research run `01a15aed-e65f-7799-8a70-1ea41bb48001` completed both steps on Arlo after restarting its older trigger server; both result callbacks returned 204 and both summaries are persisted. Agent dispatch HTTP failures now identify the affected run in logs.
- Operations: existing Agents need a pause/start to load the workflow trigger route; the worker and recovery-pass documentation now describes Agent sessions consistently.

### 2026-10-20 — AF-389 — run steps as sessions in the owning Agent

- Changed: Workflow steps no longer run in isolated per-attempt Kubernetes Jobs. Each step runs as a new session in the running Agent, started through its private trigger server (port 8082), so the Agent's tools, Integrations, approval mode and spend limits govern it exactly as in chat. This follows the maintainer decision that workflows are governed by the Agent's configuration; AF-389 was updated to match.
- Removed: the Job builder and attempt runner, runtime image pinning (including the same-day local-image fallback), the per-attempt NetworkPolicy, the model relay route and model-call budget, the live Job test suite and its `test-workflow-runtime` target. Declared step capabilities no longer gate admission.
- Added: the trigger server's `workflow-steps` start/stop endpoints and step runner (Hermes `/v1/runs` events, OpenClaw `/v1/chat/completions`); `failure` callback (retry, or BLOCKED when the Agent asks for an approval); `dispatched_at` so a step is sent at most once. The event worker dispatches immediately; the scheduled pass recovers.
- Schema: unreleased `a38901e8a003` edited in place — `workflow_run` drops `image`, `model` and `profile`; `workflow_attempt` drops `model_calls` and adds `dispatched_at`.
- Configuration: `WORKFLOW_RUNTIME_BASE_URL` is now the Agent-pod callback. Local Compose derives it from `API_PORT`; the worker gets the k3d kubeconfig. Agents started earlier need one restart to load the new trigger server.
- Verification: 30 workflow-run, 18 trigger-server (one against a fake Hermes API), builder, workflow and public-contract tests (181 total) plus API lint/format/types and the migration-head check pass.

### 2026-10-20 — AF-389 — local imported runtime images

- Fixed: Starting a run on a local k3d installation failed with “The Agent's running image is not available yet” while the Agent was running, because images imported into k3d report only a bare `sha256:` config ID and no registry digest. With `ENVIRONMENT=local`, admission now pins the node-local image reference the running container reports. Other environments still require a registry digest.
- Changed: Start failures show one inline alert (fixed title plus the server's reason) instead of a nested error card.
- Verification: 60 Kubernetes-client, workflow-run and public-contract API tests (including a new local-image case), API lint/format/types, UI types/lint and 40 workflow browser tests pass. The running local Agent resolves to `docker.io/library/hermes-base:0.2.10`. A live model run was not started.

### 2026-10-20 — AF-389 — resolve tagged runtime images when starting runs

- Reproduced: both Hermes and OpenClaw tagged-image start regressions returned the screenshot's 409, “Workflow execution requires a runtime image pinned by digest”, at the expected HTTP assertion.
- Changed: admission resolves tagged images from the running Agent container's pullable Kubernetes image identity and saves the immutable image on the run. Existing explicit digest settings still work. Missing image evidence returns an actionable 409; Kubernetes lookup failure returns 503; neither queues work. Sidecars, terminating/stopped containers and bare CRI/config IDs cannot supply an image pin. No registry credentials, new environment fields or schema changes are needed.
- Verification: 129 Kubernetes/workflow/public-contract tests passed in the combined run; the two failure-case fixtures initially tagged the wrong runtime and both passed after correction. API lint/format/types and whitespace checks pass. Native model execution was not rerun for this admission change.


### 2026-10-20 — AF-389 — integrate latest staging

- Updated: Fast-forwarded this branch to `origin/staging` at `f2a933fa`, then restored the existing uncommitted text-only workflow changes. Combined workflow controller registration with Sync Provider wiring and kept both change-log histories. Run views now fit the shell-owned frame while retaining the mobile-header visibility behavior. Preserved staging's editor conflict notices, base-revision snapshots, capability caching and access-loss fixes.
- Schema: No-op merge `f8740a67b788` joins workflow execution `a38901e8a003` with staging `a4e9c2d7b615`; no database operation is performed by the branch update.
- Verification: API lint/format/types, UI types and focused lint, single-head/whitespace checks, 71 workflow/public-contract API tests and 40 workflow browser tests pass after restoration. The workflow changes remain uncommitted; the pre-update stash is retained as a recovery copy.


### 2026-10-20 — AF-388 — review follow-ups on PR #308

- Reproduced: after a 409, a failed capabilities refresh hid the Workflows tab and discarded the draft; "Load current revision" silently replaced another user's change and reported success in the error style; after a 403 the cached Agent permissions kept Save enabled; a 4,000-emoji description the API accepted failed UI response validation.
- Changed: a failed capability refresh keeps the last known state; loading the current revision lists what changed since the edit began in a neutral notice; a 403 refetches Agent permissions; length limits count code points and saved snapshots are read without input limits.
- Verification: four new browser tests fail without the fix and pass with it; 152 workflow, platform-setting and Agent detail browser tests pass; UI types and lint pass.

### 2026-10-19 — AF-389 — defer file artifacts and shared storage

- Changed: Reduced WF02 to isolated reasoning execution, durable progression/cancellation, per-step summaries and a final text result. Later steps receive completed text summaries from PostgreSQL. Removed artifact/storage implementation, environment/Helm fields, file API/UI, unshipped artifact tables/purge triggers and boto3 dependencies. Existing output-description fields remain compatible authoring metadata and guide text results. The runtime callback URL and module-owned bounds remain. Retention now applies only to settled text inputs/checkpoints/history.
- Follow-up: Shared S3-compatible storage, module-owned buckets and workflow file artifacts (publication, handoff, preview/download, retention and deletion) belong in a separate task/PR. The removed implementation is preserved only in an ignored local archive for reference; it is not part of the shipped scope.
- Verification: 71 focused workflow/settings/public-contract API tests and 36 browser tests pass. API/UI lint and types, formatting, migration-head and offline Helm renders pass. Both attempted live runtime tests exhausted their bounded retries after upstream model failures. A separate minimal request confirmed HTTP 401 with the existing test key; no live text-runtime pass is claimed. The disposable cluster was cleaned up, and prior file-based live acceptance is historical.


### 2026-10-19 — AF-389 — simplify configuration and share object storage

- Changed: Removed environment authoring/execution toggles. Platform Settings owns authoring, initially off; running saved versions remains independent. Execution availability requires the shared storage endpoint and credentials, alongside existing start-time authority/lifecycle/runtime checks. The shared S3-compatible client uses `STORAGE_S3_*`; workflows own the private `workflow-artifacts` bucket and fixed limits/retention in their module configuration. The runtime callback URL remains infrastructure configuration for isolated Jobs. Updated Helm/Helmfile, `.env.spec`, feature and operations guidance. Per-Agent workflow settings remain future work.
- Verification: 74 workflow/settings/storage integration tests and 2 public API contract tests pass, including real private Garage bytes, incomplete-storage denial and execution with authoring disabled. API lint/format/types and both offline Helm renders pass; rendered assertions cover shared storage, default/custom callback URLs, removed flags and retained NetworkPolicy. The live two-runtime suite was not rerun for this refactor; prior evidence below predates it.


### 2026-10-17 — AF-389 — run UI aligned to the design gallery

- Changed: Start, run detail, output preview and cancel confirmation now take the full page (no Agent header/tabs) and follow gallery screens 10, 11, 29, 30, 37 and 38 (run header and status badge, Steps rail, summary/outputs/activity cards, dedicated preview page, “Keep running”/“Cancel run”). Run state label `RUNNING` reads “Running”. Gallery elements with no WF02 data (record counts, connector names, approvals) are intentionally omitted. `ConfirmationDialog` gains an optional `cancelLabel`. Follow-up: the start screen reuses the run page's step rail and full-width card; the redundant back button is removed; outputs are one card; completed runs show the model's final summary (`final_summary` on run detail, read from the last checkpoint, no schema change); file preview is full width with Markdown rendering and a download-only card for other types. 27 workflow API tests, the public contract tests and 154 browser tests pass.
- Verification: 36 workflow browser tests, UI types and lint pass; screenshots were recaptured and compared against the gallery.

### 2026-10-17 — AF-389 — locally verified implementation

- Implemented in this worktree: explicit immutable-version/input starts with stable duplicate identities; durable run/attempt/checkpoint/history ledger and transactional Domain Event wakeups; fresh pinned native reasoning Jobs and current-authority/generation/deadline/model-call fences; private artifact staging/readback/SHA-256/READY, active references, 30/90-day retention and scoped soft-deletion purge; input/run/progress/history/cancel/file UI. Business actions and native commands remain rejected at admission. Original POCs and agreed UI sources are unchanged.
- Schema: additive `a38901e8a003` after `c32e42bb0396`. Approved workflow-owned cascades preserve existing aggregate deletion, with exact-key purge intents retained independently for operator cleanup. No live schema or data was changed during implementation.
- Verification: 72 affected migrated workflow/storage/public-contract API tests, 36 workflow browser tests, 130 existing chat/conversation/communication API tests, API lint/format/types, UI types/lint, single migration head and chart rendering pass. Real private Garage S3 tests prove byte/checksum validation, anonymous denial and exact-key deletion. Both digest-pinned native runtimes pass a two-step live artifact transformation using production APIs/ledger, migrated PostgreSQL and private S3; cluster probes verify fresh homes, absent control/service-account credentials, stale admission fencing and protected-canary/metadata/Kubernetes denial while the API remains reachable. The probe waits for bounded asynchronous CNI policy convergence; failed/interrupted harness attempts are not counted as acceptance evidence.
- Review: independent code-review-and-quality findings are resolved and the follow-up review is clear. Regressions cover stale concurrent admission, checksum-verified checkpoint handoff, paused-run stop/restart, duplicate paused wakeups and deletion-relative upload drain. The concurrency regression fails when its model-call bound is intentionally weakened and passes with the restored condition. Browser regressions cover Organization-switch cache/preview isolation and immediate concealment after a settled run's file request observes revoked access. Helmfile forwards configured bounds and retention as well as storage/admission settings.
- Verification limit: `make test-api` was interrupted before completing. The two observed `test_integration_isolation.py` failures (`backfill_preserves_routes_shared_sources_and_gateway_tokens` and `generation_downgrade_requires_stopped_sharepoint_and_retains_latest_rotated_grant`) both pass in a focused rerun; no full-suite pass is inferred. No version bump or unrelated AF-197 change.

### 2026-10-15 — AF-388 — CI audit projection test setup

- Reproduced: `ci-api / Test` failed because Redis was unavailable, leaving the workflow-setting event delivery pending. The audit test attempted processing without establishing its required enqueued state, so no projection was produced. The same assertion failed locally with `REDIS_URL=redis://127.0.0.1:1/0` before the fix.
- Changed: The test explicitly marks the persisted delivery enqueued before invoking the real processor, following neighboring audit tests, and asserts successful processing before checking the durable audit record. Production delivery/admission behavior is unchanged.
- Verification: The exact failing case and all 64 affected workflow/settings/public-contract tests pass with Redis still unavailable. API lint/format/types and whitespace checks pass. The full CI suite will rerun on the pushed fix.


### 2026-10-15 — AF-388 — [PR #308](https://github.com/aai-labs/agent-barn/pull/308)

- Evidence: Seven inspected screenshots are included in [PR #308](https://github.com/aai-labs/agent-barn/pull/308), covering editor/inputs, desktop/mobile saved cards, immutable-version history, Platform enablement and hidden disabled navigation. Screenshots remain PR evidence rather than repository files. The rendered UI uses synthetic request fixtures; three capture scenarios passed. No live persistence or execution is inferred from screenshots.
- Verification: Latest affected runs passed 64 workflow/settings/public-contract API tests, 29 Platform trial settings API tests and 148 workflow/Platform settings/Agent detail browser tests. API lint/format/types, UI types/lint, migration-head and whitespace checks passed; full suites were not repeated after the follow-ups.
- Scope: Excluded an unrelated inherited memory-test change from the PR diff. Excluded the MDP-119 research/prototype files and their index entry from the PR at the user’s request. No release or deployment changes accompany PR preparation.


### 2026-10-15 — AF-388 — hide disabled Workflows UI

- Changed: The Agent Workflows tab and its content require the enabled installation capability as well as Agent read permission. Disabled direct/legacy links fall back to an available Agent tab without fetching workflow content. A failed capability read hides the tab; existing capability-cache freshness still applies.
- Scope: UI visibility only, per user clarification. Existing API reads, mutation admission and saved data are unchanged.
- Verification: Both direct and legacy-link regressions failed on the visible tab before the fix, then passed. All 148 workflow, Platform workflow settings and Agent detail browser scenarios passed; UI types/lint and whitespace checks passed.


### 2026-10-15 — AF-388 — staging integration

- Changed: Merged staging through `fdb9b670`, preserving the uncommitted WF01 work. Platform Settings now extends staging’s existing composition with Workflows alongside Agent Memory and Signup & trials. Onboarding routes, trial cleanup and both sets of public API operations are retained.
- Schema: Merge revision `c32e42bb0396` joins workflow head `a38802d7f002` and staging head `d72b85f19c40`. The earlier migration-merge follow-up is resolved. Historical-schema preservation checks use SQL for columns present at that revision rather than the current Agent ORM model.
- Verification: 64 focused workflow/settings/public-contract API tests, 29 Platform trial settings API tests and 45 workflow/Platform Settings browser scenarios passed after integration. API lint/format/types, UI types/lint, the migration-head check and whitespace checks passed.
- Follow-up: WF01 remains pending review on the updated branch; merge/deployment coordination remains pending. No release or running database changes accompany the integration.


### 2026-10-15 — AF-388 — Platform workflow authoring setting

- Delivered: Platform Settings → Workflows provides an explicit Save/Cancel authoring toggle across Organizations. A saved choice overrides the environment default without a redeploy. Disabling authoring blocks creation, new versions and archive while preserving inspection; existing Agent authority remains required, and execution stays unavailable.
- Changed: Two Platform Admin GET/PUT operations, singleton settings migration `a38802d7f002` after `a38801c6e001`, atomic Platform-scoped audit events, effective capability/action checks and workflow-cache invalidation. The shared Platform Settings page now composes separate Agent Memory and Workflow sections.
- Verification: All 64 focused workflow, Platform Memory settings and public-contract API tests passed, including persistence, immediate admission, admin/read-only-key authority, audit projection/rollback and migration preservation. All 35 workflow and Platform Settings browser scenarios passed. API lint/format/types, UI types/lint, migration-head and whitespace checks passed.
- Follow-up: Generation and execution remain deferred. No release, deployment or runtime change accompanies this setting.


### 2026-10-15 — AF-388 — completion of query and validation follow-up

- Delivered: List/history page positions survive reload through validated URL parameters; returning from a definition retains the list page. Invalid page values fall back to page one, empty out-of-range pages offer first-page recovery, and legacy workflow links retain page parameters. List summaries and lazy query/cache behavior from the preceding improvement remain in place.
- Verification: Browser regressions first failed at the missing page URL parameters, then passed for reload, return navigation and invalid/out-of-range page recovery. All 26 workflow browser scenarios passed, including long and non-Latin labels persisting distinct valid internal keys without exposing them. The completion API run passed all 33 workflow/public-contract tests; API lint/format/types, UI types/lint and the migration-head check also passed. Earlier full-suite results below predate these improvements.
- Follow-up: No new review was started. The delegated improvement run ended at the Claude provider limit; no final Opus opinion is claimed for these improvements. No execution/generation, release or deployment changes accompany this follow-up.


### 2026-10-15 — AF-388 — validation, query and component improvements

- Changed: Fields explain errors after blur and save validation retains its section links. Hidden input-key normalization accepts ordinary punctuation, numeric starts, accents, long labels and non-ASCII labels; collisions identify the matching input label. Existing saved snapshots remain unchanged.
- Queries: Workflow cards consume a compact, tenant-scoped SQL summary projection. List/history reads occur only in their visible views. Structured scoped keys and a 30-second freshness window support cache reuse; successful saves seed the detail cache from the response, while scoped lists/history and mutation authority/conflict failures invalidate appropriately. Organization switching evicts workflow caches. Server pagination remains 20 by default/100 maximum; the subsequent completion follow-up adds URL page state.
- Components: Cards, list, history, pager, text fields, input editor and save-error presentation have separate feature-local components; the shared section rail still serves editing and saved inspection.
- Verification: Opus’s implementation run recorded 23 passing workflow browser scenarios and a passing walkthrough capture. The parent completed 33 passing API/public-contract tests, API/UI static checks and the migration-head check, and synchronized the documentation. The delegated run and its continuation hit Claude API rate limits before a final opinion; no Opus approval is claimed for these improvements.


### 2026-10-15 — AF-388 — workflow cards and internal input keys

- Changed: Workflow definitions appear as individual responsive cards with outcome descriptions, step/input counts, saved versions and archive status. Cards open the saved definition. Input keys stay internal in editing and saved inspection; label edits still derive them automatically and validation directs users to the label.
- Verification: All 20 workflow browser scenarios pass, including card summaries/navigation and hidden keys with persisted derivation; UI types/lint also pass. No review is requested, per the user’s instruction.


### 2026-10-15 — AF-388 — label-derived input keys

- Changed: Input labels derive read-only keys in the editor (trim, lowercase, whitespace to hyphens). Label changes update the draft key; existing keys remain intact until their label changes. API/UI validation now accepts hyphens alongside existing underscores; uniqueness and length limits remain enforced.
- Verification: Browser regression reproduced the old unchanged key after a label edit. All 29 workflow API tests and 19 workflow browser scenarios pass, as do API lint/format/types and UI types/lint. No additional review is requested, per the user’s instruction.


### 2026-10-15 — AF-388 — manual authoring and Agent tab integration

- Delivered: **Create workflow** → directly enter/edit workflow details, outcome, steps, typed inputs and output descriptions → explicitly save an immutable version. Add/remove/undo the most recent removal/reorder all retain edited fields. A shared numbered step rail and focused panel support both editing and saved inspection; compact Overview/Version history tabs share the divider baseline, and archive uses the actions menu. Creation fills the content width. Validation opens and links invalid sections with one-based field labels, retains edits and blocks invalid client submissions; API errors use the same panel labels. Removal preserves keyboard focus; lost save authority disables edits while retaining draft section navigation.
- Navigation/authority: Workflows is an Agent tab alongside Chat and Memory, governed by `agent.read` independently of `activity.read`. Existing `/workflows` links redirect to `?tab=workflows` and retain the selected definition. Leaving the tab clears the definition query. URL Organization/Agent identity keys embedded state; Organization switching drops unsaved drafts. Header metadata/actions wrap and tabs scroll on narrow screens. Viewers inspect; Editors author through current effective permissions. Query keys and invalidation remain scoped by Organization/Agent.
- Changed: `api/domains/workflows/`, seven additive public authoring/read operations and their operation inventory, and `web/src/features/workflows/`. Unreleased migration `a38801c6e001` follows `c42e91b7a603`, adds definition/version constraints and immutable-version protection, and preserves existing Agents. Generation-specific code, tests, unreleased table creation and configuration were removed with the scope reduction. Saved definitions/versions are unchanged by that removal.
- Configuration: `WORKFLOW_AUTHORING_ENABLED=false` by default; local ignored configuration explicitly sets it true and the recreated API reports authoring enabled for Archie. `.env.spec`, Helm/Helmfile and [operations](../../guidelines/operations.md#workflow-authoring-wf01) document the gate. No workflow model/provider credentials or runtime image changes are required.
- Verified: API lint/format/types, migration head check, UI types/lint and Helm renders with the installation gate both off/on pass. The final manual-only full suites passed: 4,443 API tests with one existing skip and 718 browser tests; 30 focused API/contract tests also passed. Opus 5.5 round 7 approved with two documentation corrections, now applied. The subsequent direct-editor change has a browser regression that failed on the hidden Workflow name field before the fix; all 18 focused workflow browser tests and UI types/lint pass for the simplified creation flow. Opus 5.5 round 8 approved that final UI change with no blocking or required findings.
- Evidence: Screenshots and recording use the real UI with browser fixture data; the walkthrough records direct manual creation, section editing, removal/undo, saving and immutable version inspection.
- Follow-up: Coordinate the merge; staging has a sibling migration branch and will require `make merge-heads` when integrating there. No version bump, run start, provider effect or unrelated ticket change accompanies WF01.
