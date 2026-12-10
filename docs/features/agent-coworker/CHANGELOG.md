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

## Changes
