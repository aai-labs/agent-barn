# Agent Coworker — change log

Status: Active
Epic: AF-509
Related context: [`SCENARIOS.md`](SCENARIOS.md), [`../agents.md`](../agents.md), [`../templates-and-skills.md`](../templates-and-skills.md), [`../web-chat.md`](../web-chat.md), [`../integrations.md`](../integrations.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md)

Make Agents behave like coworkers: short replies with the detail in a file, one
focused question when a request is unclear, polite declines outside their role,
credentials kept out of chat, and plain words for schedules and failures. Progress is
measured with the fixed scenarios in [`SCENARIOS.md`](SCENARIOS.md).

## Current state

- Delivered: the scenario checklist and the baseline results below.
- In transition: none.
- Next: S1 "Talks like a coworker": a platform coworker block every Agent receives,
  a goal-based Role Scope, per-integration gateway notes, plain-language schedules in
  the platform templates, and plain Web Chat copy for failed model calls.
- Later: S2 remembers and stops re-asking; S3 failures and progress visible; S4 see
  schedules; S5 control schedules.
- Blockers: none.

## Results

Scenarios passed per runtime (a scenario passes when 2 of its 3 runs meet its rule).

| Run | Runtime | Communication (1, 2, 9) | Scope (3, 4) | Credentials (5, 6) | Counted total (of 7) |
|---|---|---|---|---|---|
| Baseline | Hermes | 0 of 2, 9 not graded (1 run) | 2 | 0 | 2 of 6 graded |
| Baseline | OpenClaw | 0 of 2, 9 not graded (1 run) | 2 | 0 | 2 of 6 graded |

## Changes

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
