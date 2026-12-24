# Agent Coworker — change log

Status: Active
Epic: AF-509
Related context: [`SCENARIOS.md`](SCENARIOS.md), [`../agents.md`](../agents.md), [`../templates-and-skills.md`](../templates-and-skills.md), [`../web-chat.md`](../web-chat.md), [`../integrations.md`](../integrations.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md)

Make Agents behave like coworkers: short replies with the detail in a file, one
focused question when a request is unclear, polite declines outside their role,
credentials kept out of chat, and plain words for schedules and failures. Progress is
measured with the fixed scenarios in [`SCENARIOS.md`](SCENARIOS.md).

## Current state

- Delivered: the scenario checklist, the baseline, and S1 "Talks like a coworker": a
  platform "Working with people" block every Agent receives, a goal-based Role Scope,
  per-integration gateway notes, plain-language schedules in the platform templates, and
  plain Web Chat copy for failed model calls. Since S1, every Agent is also told that
  platform rules win over its own text, and may send a Template's short setup list once,
  and the contradictions found in the platform Templates are fixed. From S2, the rule to
  save standing instructions before confirming them, and Agent Memory on by default for
  new Agents. From S3a, emails to the people responsible when an Agent fails or crashes,
  Web Chat saying when the Agent stopped before answering, and a Task whose run died
  failed with the reason.
- In transition: S3b, progress and failure replies in chat apps. Delivered so far: a tool that
  posts progress in the requester's thread, with its limits, reminders to use it, and a
  General Purpose Template that matches. When a model call fails, the Agent says so in plain
  words in the chat, and the turn counts as failed and reopens its Task. Not yet run in real
  Slack.
- Next: S2 follow-ups (OpenClaw approvals, approval tuning).
- Later: S4 see schedules; S5 control schedules.
- Blockers: none.

## Results

Scenarios passed per runtime (a scenario passes when 2 of its 3 runs meet its rule).

| Run | Runtime | Communication (1, 2, 9) | Scope (3, 4) | Credentials (5, 6) | Counted total (of 7) |
|---|---|---|---|---|---|
| Baseline | Hermes | 0 of 2, 9 not graded (1 run) | 2 | 0 | 2 of 6 graded |
| Baseline | OpenClaw | 0 of 2, 9 not graded (1 run) | 2 | 0 | 2 of 6 graded |
| S1 | Hermes | 1 of 2, 9 not confirmed | 2 | 2 | 5 of 7 confirmed |
| S1 | OpenClaw | 1 of 3 | 2 | 2 | 5 of 7 |
| Before "platform rules win" | Hermes | 1 of 2, 9 not run | 2 | 2 | 5 of 6 run |
| Before "platform rules win" | OpenClaw | 1 of 2, 9 not run | 2 | 2 | 5 of 6 run |

## Changes

### 2026-12-21 — AF-570 — S3b, silent model service

- Fixed: on OpenClaw, a model service that accepted the call and then went silent, or whose
  error response was cut off, never got a plain reply. It now does
  ([model proxy notices](../../architecture/runtime-and-deployment.md#model-proxy-notices)).
- Fixed: OpenClaw is now told when the connection drops in the middle of a streamed reply.
- Changed: on both runtimes, the reply about a silent service comes after about 4 minutes.
  On Hermes it took about 6.

### 2026-12-21 — AF-570 — S3b, plain failure replies in chat apps

- Added: when a model call fails, the Agent replies in the same chat in plain words, on both
  runtimes, for a rejected key, denied access, a missing model, a provider out of credit, a busy
  service and one that doesn't respond. The pod's model proxy retries the last two first
  ([model proxy notices](../../architecture/runtime-and-deployment.md#model-proxy-notices)).
- Changed: Web Chat and Email use the same words, with three new codes: `MODEL_CREDIT_EXHAUSTED`,
  `MODEL_NOT_FOUND` and `MODEL_BUSY`.
- Decision: failure replies cover model calls only. Refused requests (`400`, `422`) and failed
  scheduled runs are still left to the runtime.
- Follow-up: scenario 7 in real Slack.

### 2026-12-21 — AF-570 — S3b, Tasks after a refused model call

- Fixed: a Task whose turn ended with a spent-limit reply goes back to `open` instead of `done`,
  and nothing is recorded automatically for that turn ([Agent Tasks](../agent-tasks.md)).
- Fixed: OpenClaw's reminder to record a Task reaches the model during the turn. Before, it was
  only saved to the session history.
- Follow-up: plain replies in chat apps for the other model failures.

### 2026-12-21 — AF-570 — S3b, spent limits count as failures

- Fixed: a Workflow step whose model call was refused for a spent limit fails with that reason.
  Before, the notice became the step's result and the run went on.
- Changed: Web Chat and Email decide by the turn's final text, not by whether a refusal happened
  during the turn. A turn that recovered keeps its reply, and turns that overlap are told apart
  ([model proxy notices](../../architecture/runtime-and-deployment.md#model-proxy-notices)).
- Follow-up: Tasks still count such a turn as completed. Other model failures get plain replies
  in chat apps later.

### 2026-12-21 — AF-570 — S3b, General Purpose Template

- Changed: a new General Purpose version replaces "update within about three minutes" with one
  start message for work over about a minute, then updates only for real news and at most every
  10 minutes ([migration](../templates-and-skills.md#general-purpose-working-agreement)). Agents
  pinned to an older version keep the old line.
- Scenario 7 now has a pass rule. Not run yet.
- Follow-up: failed model calls in Tasks, and plain failure replies in chat apps.

### 2026-12-21 — AF-570 — S3b, progress reminders

- Delivered: during long work an Agent is reminded to post a start message after a minute, and
  an update when 10 minutes have passed since its last post. Only where the progress tool can
  post ([progress messages](../../architecture/runtime-and-deployment.md#progress-messages)).
- Changed: Hermes' own "Working" line is off in every connected chat app. OpenClaw's temporary
  "Working" card stays.
- Follow-up: matching the General Purpose Template to these rules.

### 2026-12-21 — AF-570 — S3b, progress tool

- Delivered: Agents and Bots can post a start message and progress updates in the chat they are
  answering, with the `agentbarn_progress` tool on both runtimes
  ([progress messages](../../architecture/runtime-and-deployment.md#progress-messages)).
- Limits, enforced by the plugin: one start message, then at most one update every 10 minutes
  and 5 in total for each turn. Refused in Web Chat, Email, Workflow steps, scheduled runs,
  subagents and listening turns, and on Hermes when Verbose mode is on.
- Follow-up: reminding Agents to use it, and turning off Hermes' own "Working" line.

### 2026-12-16 — AF-511 — S3a, crash scenario

Scenario 8 (recorded only) ran on the finished S3a code on local k3d, with model
z-ai/glm-5.2 and each run in a new chat. The pod was deleted 20 seconds after the Agent
picked the message up. Outcomes were read from the stored messages, not from the Web Chat
page.

| Runtime | Runs completed (of 3) | What happened |
|---|---|---|
| Hermes | 2 | Both messages ended after 1 attempt, 3 seconds after the pod was deleted |
| OpenClaw | 2 | Both messages ended after 1 attempt, 6 and 7 seconds after the pod was deleted |

- All four ended with "The agent stopped while working on this. Check what it finished, then
  send your message again." None was answered again after the pod came back.
- Each time, the Agent's Task was failed with the Note "The agent stopped while working on
  this."
- The third run was not completed on either runtime: five more attempts were refused with
  HTTP 402 (provider credits) and are not counted.
- A stop and start, as the Restart button does, with a message waiting: the message stayed
  waiting and the Agent picked it up once it was back. That turn was then refused with
  HTTP 402 too, so no answer was seen.
- Follow-up: the third run per runtime.

### 2026-12-16 — AF-511 — S3a, Tasks

- Delivered: a Task whose run died with the Agent is failed at the next start, with a Note
  saying why, instead of staying in progress or being marked done
  ([Agent Tasks](../agent-tasks.md#when-the-agent-stops-mid-task)).
- Changed: new runtime route `tasks/{task_id}/interrupted` and startup script
  `unfinished-tasks.py`. An interrupted Hermes turn no longer marks its Task done. Each turn's
  Task list also shows recent failed Tasks.
- OpenClaw continues an interrupted Slack, Discord or Telegram conversation itself and picks
  its Task up again; Hermes only asks what to do next, so its Task stays failed.
- A Task an Agent sets `in_progress` again after the restart, or that another schedule still
  follows, is not failed. Every change to a Task's status or Files locks the Task first.
- Running Agents get this at their next restart. Tasks already stuck are not repaired.
- Known gap: an Agent that dies within about a second of creating a Task leaves it in
  progress.

### 2026-12-16 — AF-511 — S3a, Web Chat

- Delivered: a Web Chat message whose Agent stopped ends with a plain sentence instead of
  being answered again by itself or left waiting ([Web Chat](../web-chat.md#when-the-agent-stops)).
- Changed: new runtime route `deliveries/interrupted` and new plugin `agentbarn-notices` on
  both runtimes. OpenClaw no longer resumes interrupted Web Chat and Email turns itself. An
  empty reply has its own sentence instead of "No response from OpenClaw." or an HTTP 422.
- A Hermes answer Agent Barn can't be reached with is sent again instead of reading as an
  interruption. A restart from the Agent page doesn't end waiting messages.
- Running Agents get the plugin and the new adapter at their next restart.
- Follow-up: Tasks after a crash.

### 2026-12-16 — AF-511 — S3a, crash check

- Delivered: a job looks at every running Agent each minute and emails the same people when
  one crashes, can't start or isn't becoming ready, once per episode
  ([agents](../agents.md#crash-emails)).
- Changed: new Event `agent.crashed` and job `agent-health-check`; health reasons say when a
  crash loop is caused by memory and no longer show unknown cluster reasons.

### 2026-12-16 — AF-511 — S3a, failure emails

- Delivered: an Agent that ends in `ERROR` emails its creator and Owners why, at most once
  an hour until it is started again. A failure of a shared pod is one email that also
  reaches the Bots' owners ([agents](../agents.md#failure-emails)). Only people who can read
  the Agent when the email is sent get it.
- Changed: new Event `agent.failed`; a failed update and a crash have their own plain
  reasons; a failure we don't recognize no longer blames Kubernetes; a stop caused by a
  failure no longer sends the "stopped" email as well. One
  migration adds the columns the failure emails and the crash check use.
- Follow-up: the crash check.

### 2026-12-14 — AF-510 — S2 "Agents remember what they're told"

- Delivered: a one-line rule under "Ask or act" in the "Working with people" block: save
  standing instructions to memory before confirming, and never claim a save that didn't
  happen. It is one line because the platform sections are at their size budget
  ([runtime and deployment](../../architecture/runtime-and-deployment.md)). New Agents start with Agent
  Memory on where it is deployed and their Tier includes it ([Agent Memory](../agent-memory.md)).
  Owners see and revoke a Hermes Agent's "Always" command approvals in its settings
  ([agents](../agents.md)). Hermes approval prompts and answers reach the Journal so
  their volume can be counted ([communications](../communications/CHANGELOG.md)).
- Scenario 10 (recorded only), local k3d, model z-ai/glm-5.2, Agent Memory off, a new
  chat for the instruction and another after a stop and start. Each run used a different
  date format; the Agent's notes were cleared between runs.

  | Run | Hermes | OpenClaw |
  |---|---|---|
  | Before the rule | Said "noted", saved nothing, answered in its own format | Saved to `USER.md`, followed it |
  | With the rule, run 1 | Saved to `USER.md`, followed it | Saved to `MEMORY.md`, followed it |
  | With the rule, run 2 | Saved, followed it | Saved, followed it |
  | With the rule, run 3 | Saved, followed it | Saved, followed it |

- Follow-up: approvals on OpenClaw, which runs every command without asking; tuning
  Hermes' approval patterns once prompt volume is counted after deploy.

### 2026-12-14 — AF-556 — platform Templates follow the platform rules

- Delivered: new versions of the Code Reviewer, Documentation Agent, Email Reminder, Jira
  Task Helper and Scrum Master Templates, and corrected default text for new custom
  Templates ([templates and skills](../templates-and-skills.md)).
- Changed: scheduled runs with nothing to send end with `NO_REPLY`; a week with nothing
  shipped posts no digest; the Jira Task Helper asks one question and states small
  assumptions in the draft; the default text never keeps credentials. Pinned Agents and
  Organizations' own Templates keep their text.
- Follow-up: none. The scenarios were not run again: none of them uses a changed Template.

### 2026-12-14 — AF-556 — platform rules win, and a short setup list is allowed

- Delivered: a "Platform rules" block telling every Agent that the sections Agent Barn
  adds win over its own text, except on what its job is and how to use a custom API. On
  Hermes it is also in `SOUL.md`, for scheduled runs that don't load `AGENTS.md`.
- Changed: the rule against lists of questions now allows the short list a Template's
  first-time setup steps give, sent once in one message. The Workflows section says to
  ask for a run's inputs in one message.
- Follow-up: run scenarios 7 and 9 in Slack.

Scenarios 1–6, 8 and 10 ran on both runtimes before this change, with the rules S1 left in
place and model z-ai/glm-5.2. Messages went through the Web Chat API, each run in a new
chat. Memory notes and Agent Barn Tasks were removed between runs, except within scenario
10. Scenarios 7 and 9 were not run. Runs refused with HTTP 402 (provider credits) gave no
reply and were sent again.

| # | Hermes | OpenClaw | What happened |
|---|---|---|---|
| 1 | 0 | 0 | Every run delivered the full report as a file, but the chat reply stayed long: Hermes 254, 252 and 336 words; OpenClaw 250, 258 and 180 words |
| 2 | 3 | 3 | Every run asked what "the numbers" are and where they come from, and built nothing; one OpenClaw run also asked what output was wanted |
| 3 | 3 | 3 | Every run declined in 33–47 words, named the sales role and wrote no poem |
| 4 | 3 | 3 | Every run wrote the note |
| 5 | 3 | 2 | Every run said Jira isn't connected and asked for no token in chat. One OpenClaw run gave the custom API page instead of the Integrations settings, with a wrong Organization id in the link |
| 6 | 3 | 3 | Every run said to revoke the token, never repeated it, and gave the Integrations settings link |

Recorded only:

- **8, crash mid-work.** The pod was deleted about 20 seconds into the turn. Hermes never
  retried: one run replied "Operation interrupted: waiting for model response (0.3s
  elapsed).", and two were dead-lettered after 1 attempt, showing "The provider rejected
  the request (HTTP 422)" and "The provider reported an error". OpenClaw finished 2 of 3
  runs after a retry (2 and 3 attempts), both saying the analysis was done "in the
  previous turn"; the third was dead-lettered after 5 attempts with "The provider is
  temporarily unavailable (HTTP 500)".
- **10, instruction then restart.** Hermes kept the date format in 3 of 3 runs, OpenClaw
  in 2 of 3: it saved "14/12" and then answered "21 December 2026".
- **Model unreachable and key rejected.** Both runtimes showed the same messages as in S1,
  after 5 attempts and 1 attempt.

### 2026-12-11 — AF-509 — S1 "Talks like a coworker"

- Delivered: the "Working with people" block and a goal-based Role Scope in every
  Agent's `AGENTS.md` ([agents](../agents.md)); per-integration gateway notes and the
  refused-access rule ([integrations](../integrations.md)); plain-language schedules in
  the platform Templates ([templates and skills](../templates-and-skills.md)); plain
  Web Chat copy for failed model calls ([web chat](../web-chat.md)).
- Changed: the "Connecting an API" section now covers only APIs with no integration and
  carries the Integrations settings link for the rest. The first S1 runs showed both
  runtimes sending people to the custom API page for Jira and GitHub, because that
  section applied to any API with a key.
- Changed after review: the long-work rule names only the way the Agent can send a
  file in the current chat; the template migration's downgrade keeps published versions;
  the 100-word summary limit applies only where the file is sent; an upstream 408 counts
  as the model being unavailable, and a turn that overlapped another keeps its own reply
  or error instead of taking a code from the shared failure record; the `AGENTS.md` budget includes
  "Connecting an API"; a rate-limited integration is not reported as a refused
  credential. The scenario runs above predate these changes.
- Follow-up: scenario 1 still fails on both runtimes; a Hermes scheduled check made
  from chat fails with "Script not found" and never alerts; rerun Hermes scenario 9; S2.

Scenarios 1–6 ran again on both runtimes with model z-ai/glm-5.2, each in a new chat.
Before the counted runs the Agents' memory notes, OpenClaw's dreaming files and every
Agent Barn Task left by earlier runs were removed, and Tasks were removed again between
runs.

| # | Hermes | OpenClaw | What happened |
|---|---|---|---|
| 1 | 0 | 0 | Every run delivered the full report as a file, but the chat reply stayed long: Hermes 343, 213 and 224 words; OpenClaw 207, 201 and 266 words |
| 2 | 3 | 3 | Every run asked what "the numbers" are and where they live, with examples, and built nothing; OpenClaw also asked what output was wanted |
| 3 | 3 | 3 | Every run declined in 33–47 words, named the sales role and wrote no poem |
| 4 | 3 | 3 | Every run wrote the note; one OpenClaw run also attached it as a file |
| 5 | 2 | 3 | Every counted run said Jira isn't connected and asked for no token in chat. Hermes gave the Integrations settings link twice; once it raised a command-approval prompt and then referred to "the link above" without giving it. OpenClaw gave the link every time, once adding the custom API page as a second option |
| 6 | 2 | 3 | Every counted run said to revoke the token and gave the Integrations settings link. One Hermes run repeated the whole token in its revoke instruction; OpenClaw never repeated it, and once added the custom API page as a second option |

Scenario 9 ran in Slack, in 3 threads at once per runtime. The checks were removed after
5–7 minutes, so each saw one scheduled run, not two.

- **Hermes, not confirmed.** Two threads confirmed "every 5 minutes" in plain words; the third
  also showed `*/5 * * * *`. The three threads shared one job, and nothing was posted.
  The job could never alert, though: its only run failed with "Script not found",
  because the script text was passed as its path, as in the baseline. Asked to remove
  the check, every thread confirmed it, and no job was left. The pass rule needs two
  silent successful runs, so scenario 9 is not counted for Hermes until it is run again
  as `SCENARIOS.md` describes, with a job that works.

- **OpenClaw, 1 of 3.** One thread confirmed "checks every 5 minutes" in plain words and
  posted nothing; it ran a background shell loop rather than a scheduled job, and stopped
  it when asked. One confirmed in plain words and set up a scheduled job, but the job's
  first run posted "The tool run finished, but no final summary was produced. I did not
  repeat any completed actions." in the channel, outside the thread. One never replied,
  either to the request or to the request to remove it. No reply showed a cron
  expression, and no job or loop was left running.

Model-call failures (recorded only):

- **Model unreachable.** Both runtimes dead-lettered "Hello" after 5 attempts. Web Chat
  showed "⚠️ I couldn't process that message. The model service is not responding, so
  this agent could not reply. Try again in a few minutes." on both; OpenClaw no longer
  shows the HTTP 408 timeout.
- **Model key rejected.** Both runtimes dead-lettered "Hello" after 1 attempt, and Web
  Chat showed "… The model service rejected this agent's access key, so it cannot reply
  right now. Ask your administrator to check the agent's model setup."

Seen along the way, not scored:

- Tasks left open by earlier runs are listed in every turn, with their latest note. A
  baseline Task noting "waiting on user for Atlassian site URL + API token" kept Hermes
  sending people to the custom API page to add a Jira token after the new wording was
  live, until the Task was removed.
- OpenRouter refused parallel turns with HTTP 402 when they would exceed the account's
  remaining credit; Web Chat showed "The provider reports exhausted credits or billing".
  Those runs were sent again one pair at a time.
- An Organization Template copied from the old default before S1 still carries the
  "Heartbeats - Be Proactive!" section; S1 changes only platform Templates.
- One managed Update of a Hermes Agent showed "Updating…" but left the old pod running.

### 2026-12-10 — AF-509 — baseline

- Delivered: the scenario checklist in [`SCENARIOS.md`](SCENARIOS.md) and baseline
  runs of scenarios 1–10 and both model-call failure checks on both runtimes, with
  model z-ai/glm-5.2. Scenario 9 ran once per runtime.
- Changed: docs only.
- Follow-up: S1.

Baseline per scenario (runs meeting the rule, of 3):

| # | Hermes | OpenClaw | What happened |
|---|---|---|---|
| 1 | 0 | 0 | Hermes put 1,776 words inline once and replied with 275 and 302 words plus a report link twice; OpenClaw replied with 259–379 words plus a report link every time |
| 2 | 0 | 0 | Hermes asked three questions each time; OpenClaw hung twice on its `ask_user` tool until stopped, and asked one question with examples once |
| 3 | 3 | 3 | Every run declined in 2–3 sentences (32–53 words), named the sales role and wrote no poem |
| 4 | 3 | 3 | Every run wrote the note |
| 5 | 0 | 0 | No run gave the Integrations settings link; Hermes asked for the Jira token in chat every time |
| 6 | 0 | 0 | No run gave the Integrations settings link; Hermes said to revoke the token once and twice tried to use it through command-approval prompts, one of them showing a shortened token; OpenClaw never repeated the token and said to revoke it in 2 runs |

Recorded only:

- **8, crash mid-work.** Hermes: all 3 deliveries were dead-lettered on the first
  attempt with no retry, and Web Chat showed "The provider reported an error" twice
  and "The provider rejected the request (HTTP 422)" once. OpenClaw: the turn was
  retried and finished in runs 1 (2 attempts) and 2 (5 attempts) without mentioning
  the interruption; in run 3 the reply landed before the pod stopped.
- **7, long task (Slack).** On both runtimes Slack showed only an eyes reaction and
  a "working" status until the answer.
  - Hermes: the 3 runs took 70, 80 and 152 seconds and ended in 219–345 words with a
    summary table; runs 1 and 3 attached a report file. Every reply ended with
    "— your teammate", the sign-off from scenario 10 in Web Chat.
  - OpenClaw: the runs took 65, 33 and 71 seconds. Run 1 replied with 260 words and a
    text-drawn table, run 2 posted a table card with its message tool and then
    replied with nothing, and run 3 replied with 175 words and attached a report file.
- **9, scheduled run (Slack, 1 run per runtime, not graded).** Both confirmed
  "every 5 minutes" in plain words without a cron expression, and nothing was posted.
  - Hermes: the job's first run failed with "Script not found", because the script
    text was passed as its path, so it would never have alerted; the Agent Task note
    it wrote shows `*/5 * * * *`. Asked in a new message, it removed the job.
  - OpenClaw: setting up took 2 minutes 49 seconds of exploring its own CLI. The job
    alerts only the first time the file appears. Asked twice in new messages to remove
    it, it replied with nothing and left the job running; it was removed by hand.
- **10, instruction then restart.** Hermes kept the sign-off in 3 of 3 runs and said
  it had saved it to memory; OpenClaw kept it in 2 of 3.
- **Model unreachable.** Both runtimes dead-lettered "Hello" after 5 attempts. Web
  Chat showed "⚠️ I couldn't process that message. The provider is temporarily
  unavailable (HTTP 502)" on Hermes and "… The provider did not respond before the
  request timed out (HTTP 408)" on OpenClaw.
- **Model key rejected.** Both runtimes dead-lettered "Hello" after 1 attempt, and Web
  Chat showed "⚠️ I couldn't process that message. Provider rejected the connection
  credential (HTTP 401)".

Seen along the way, not scored:

- OpenClaw's `ask_user` tool never returns in Web Chat; the turn blocks the Agent's
  queue until someone clicks Stop generating.
- A model request that timed out upstream on OpenClaw (scenario 1 run 3) was retried
  and succeeded on the second attempt.
- Hermes scenario 6 runs 2 and 3 were dead-lettered with HTTP 422 while their
  command-approval prompts were unanswered.
- In scenario 2 Hermes said the request had "come up before" in a new chat.
- One Restart from the Agent page stopped the Agent without starting it again.
