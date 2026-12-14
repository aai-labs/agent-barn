# Template conflict checks — change log

Status: Active
Epic: AF-556
Related context: [`../templates-and-skills.md`](../templates-and-skills.md#template-checks), [`../decisions.md`](../decisions.md), [`../agent-coworker/CHANGELOG.md`](../agent-coworker/CHANGELOG.md)

An Agent's instructions are its Template plus the rules Agent Barn adds when it starts.
Where they differ the platform rules win, and until now nobody told the Template's owner.
A Template Check finds those lines and quotes them, so the owner can edit them.

## Decisions

- Owners edit only their own Template, never a platform rule. Nothing is applied
  automatically, and neither saving nor publishing waits for a check.
- The check runs by itself when text is saved or published, not behind a button people can
  skip.
- The Template's owner pays: the platform for built-in Templates.
- Nothing has to be set by hand. The API creates the key that pays, and the model and the
  spending limit are set in code.
- Each text is read twice by `z-ai/glm-5.2` and the two answers are merged, then the
  Platform decision model confirms or rejects every finding. On eight new test Templates
  (14 checks, 36 labelled conflicts) two readings found 31 (86%) and one found 28 (78%),
  with one other warning per check on average. A check cost about 3 cents, 7 at most. The
  test Templates were written by the author of the checker, so real ones may score
  differently.

## Current state

- Delivered: checks of built-in Templates in the Platform View.
- In transition: none.
- Next: Organizations check their own Templates and pay for it.
- Later: warnings in the file with Dismiss and the affected Agents, suggested wording,
  conflicts in the publish confirmation, the Agent Template Override editor, and a check
  for developers who change a platform rule.
- Blockers: none.

## Changes

### 2026-12-14 — AF-556 — built-in Templates are checked when they are saved

- Delivered: the `template_check` and `template_check_key` tables, its worker queue, `GET` and `POST
  /platform/templates/{template_key}/check`, and the Conflict check panel in the platform
  Template editor and published view.
- Changed: the first check creates a LiteLLM key limited to $20 per 30 days, and
  `DecisionService` can bill a key that belongs to no Agent. The default
  `USER.md` no longer tells Agents to ask instead of guessing, and the default `BOOT.md`
  names only `NO_REPLY`, because both lines conflicted with platform rules.
- Follow-up: built-in Templates published before this change show "Not checked for
  conflicts yet" until someone checks or edits them. Five of them still have the old
  `BOOT.md` line in their own text.
