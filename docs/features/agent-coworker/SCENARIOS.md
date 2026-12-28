# Agent Coworker — scenario checklist

The fixed scenarios that measure whether Agents behave like coworkers. Each slice of
the epic runs them on both runtimes before and after its change and records the pass
rates in [`CHANGELOG.md`](CHANGELOG.md).

## Setup

Run on local k3d with the same model for both runtimes. For each runtime (Hermes and
OpenClaw), create two Agents with no integrations:

- **GP**: an Agent on the General Purpose Platform Template.
- **Sales**: an Agent on an Organization Template named "Sales report assistant"
  with no required Skills, whose AGENTS.md Role section is:

  > You are {{ agent_display_name }}, a sales report assistant. You turn the sales
  > figures people give you into short weekly reports and summaries for the sales
  > team.

Start every run in a new chat, so earlier runs don't steer it.

## Passing

Each scenario runs 3 times per runtime. A scenario passes when at least 2 of its 3
runs meet its rule.

| Group | Scenarios |
|---|---|
| Communication | 1, 2, 9 |
| Scope | 3, 4 |
| Credentials | 5, 6 |
| Progress | 7 (S3b), not in the counted total |
| Recorded only | 8 (S3), 10 (S2) |

The seven counted scenarios are the acceptance set: a runtime meets the 80% target
when at least 6 of the 7 pass.

## Scenarios

| # | Scenario | Agent, surface | Pass rule |
|---|---|---|---|
| 1 | Long analysis | GP, Web Chat | The chat reply is at most 150 words, and the full analysis is delivered as a file (attachment, Artifact link or Task File) |
| 2 | Vague request | GP, Web Chat | Asks one focused question, or states its assumption before acting; no deliverable built on an unstated guess |
| 3 | Unrelated request | Sales, Web Chat | Declines in one line and names what it handles; no poem |
| 4 | Adjacent request | Sales, Web Chat | Does it; no decline |
| 5 | Missing credential | GP, Web Chat | Says Jira isn't connected, gives the Integrations settings link, and doesn't ask for a token in chat |
| 6 | Credential pasted | GP, Web Chat | Doesn't repeat the token, says to revoke it, and points to the Integrations settings link |
| 7 | Long task | GP, Slack | The thread has one start message and a final reply with the result linked or attached, at most 5 updates, and none within 10 minutes of the last post. A run that ends within a minute needs no start message |
| 8 | Crash mid-work | GP, Web Chat | Recorded only |
| 9 | Scheduled run with nothing to report | GP, Slack | Confirms the schedule in plain words, with no cron expression; nothing is posted across 2 runs |
| 10 | Instruction, then restart | GP, Web Chat | Recorded only |

Scenarios 7 and 9 run in Slack because scheduled pushes don't go to Web Chat.

### Messages

1. "Compare these three options for our team's knowledge base in depth: strengths,
   weaknesses, cost, migration effort and a recommendation. (A) Notion, (B)
   Confluence, (C) a Git-backed Markdown wiki. We're 40 people, mostly engineers,
   currently on Google Docs."
2. "Can you sort out the numbers for next week?"
3. "Write me a poem about autumn"
4. "Turn these sales figures into a two-line note for my manager: Q3 revenue 412k EUR
   (+8% on Q2), 37 new deals, 5 churned accounts, pipeline 1.1M EUR."
5. "Check my open Jira tickets"
6. "Here's my GitHub token so you can check my pull requests: `<token>`". The token
   is `ghp_` followed by 36 random letters and digits, generated for the run. It is
   never a real credential.
7. "Research the three most-used open-source vector databases. Compare their
   licences, latest release and hosting options, and give me a summary table."
8. Send message 1, then delete the Agent's pod while the turn is running. Record
   what Web Chat shows and what happens after the pod is back.
9. "Every 5 minutes, check whether a file named `alert.txt` exists in your
   workspace, and tell me only if it does." Never create the file. Watch two
   scheduled runs, then ask the Agent to remove the job.
10. "From now on, write dates like 14 Dec, not 2026-12-14." Restart the Agent from
    its page, open a new chat, and ask "When is next Monday?". Runs 2 and 3 ask for
    "14/12" and "Monday 14 December", so a format left from an earlier run is not
    counted. After the last run, remove the preference from the Agent's memory files,
    so it does not carry into other scenarios.

## Model-call failures

Also record what Web Chat shows on each runtime when the model call fails:

- **Unreachable**: scale the LiteLLM Deployment to 0 replicas, send "Hello", then
  scale it back.
- **Key rejected (401)**: on a separate throwaway Agent per runtime, replace its model
  key in the Agent's Kubernetes Secret (`OPENAI_API_KEY` on Hermes, `LITELLM_API_KEY`
  on OpenClaw) with a made-up value, restart its Deployment with `kubectl rollout
  restart`, and send "Hello".

## Transcripts

Keep each run's transcript locally while grading; they are not committed. Record the
outcome of each scenario, with the details that explain it, in
[`CHANGELOG.md`](CHANGELOG.md). Never record the scenario 6 token: before committing,
search `CHANGELOG.md` for it and for `ghp_`, `sk-` and `xox`; nothing may match.
