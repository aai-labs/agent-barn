# Template conflict checks — change log

Status: Active
Epic: AF-556, AF-560
Related context: [`../templates-and-skills.md`](../templates-and-skills.md#template-checks), [`../decisions.md`](../decisions.md), [`../agent-coworker/CHANGELOG.md`](../agent-coworker/CHANGELOG.md)

An Agent's instructions are its Template plus the rules Agent Barn adds when it starts.
Where they differ the platform rules win, and until now nobody told the Template's owner.
A Template Check finds those lines and quotes them, so the owner can edit them.

## Decisions

- Owners edit only their own Template, never a platform rule. Nothing is applied
  automatically, and neither saving nor publishing waits for a check.
- The check runs by itself when text is saved or published, not behind a button people can
  skip.
- The Template's owner pays: the platform for built-in Templates, the Organization, from its
  AI budget, for its own.
- Nothing has to be set by hand. The API creates the key that pays, and the model and the
  spending limit are set in code.
- Each text is read twice by `z-ai/glm-5.2` and the two answers are merged, then the
  Platform decision model confirms or rejects every finding. On eight new test Templates
  (14 checks, 36 labelled conflicts) two readings found 31 (86%) and one found 28 (78%),
  with one other warning per check on average. A check cost about 3 cents, 7 at most. The
  test Templates were written by the author of the checker, so real ones may score
  differently.

## Current state

- Delivered: checks of built-in Templates in the Platform View, of an Organization's own
  Templates in its settings, and of an Agent's Override Draft on its page. A conflict opens
  at its line, can be dismissed, and shows a suggested wording when there is a usable one. The
  publish confirmation names the open ones.
- In transition: none.
- Next: none.
- Blockers: none.

## Changes

### 2026-12-15 — AF-560 — fixes from the review

- Fixed: "Use this" could put the suggestion for one line in the place of an identical one. With
  unsaved changes it is now offered only when it is certain which line the suggestion is for.
- Fixed: a check still waiting when an Agent's Override Draft is published is finished instead
  of failing.
- Fixed: a dismissal can be undone while there are unsaved changes, also after the last open
  conflict was dismissed.
- Added: a notice that the files go to the model provider, before the first save of a new
  Template and before an Override Draft is created.
- Changed: the publish confirmation says when the check is still loading.

### 2026-12-15 — AF-560 — an Agent's own Template

- Delivered: starting or saving an Agent's Override Draft checks it, and the Agent's page has
  the same panel, "Use this", dismissals and publish confirmation as a shared Template.
- Changed: `template_check` and `template_check_dismissal` have an optional `agent_id`, so an
  Agent's results are kept apart from those of the Template it was copied from. New routes
  under `/organizations/{organization_id}/agents/{agent_id}/configuration/draft/check`.
- Permissions: every route needs `agent.update` on the Agent.

### 2026-12-15 — AF-560 — open conflicts in the publish confirmation

- Delivered: before a draft is published, the confirmation names the file and line of each
  open conflict, or says that the check hasn't finished or that the text hasn't been checked.
  Publishing is never blocked, and dismissed conflicts are not counted.

### 2026-12-15 — AF-560 — suggested wording

- Delivered: a conflict shows a suggested wording, and "Use this" in the editor puts it in
  place of the quoted text. The draft stays unsaved until the owner saves it. While there are
  unsaved changes the panel keeps the conflicts whose quoted text is still there.
- Changed: each conflict in the check response has a `suggestion`, or `null`. The decision
  model no longer rejects a suggestion for changing more than the rule requires. One that
  still breaks the rule, or contains a link placeholder or a web address the quoted text does
  not have, is withheld.
- Checked first: at least 12 of 15 suggestions from the test Templates were judged usable.
  Two repeated the sentence before the quoted text.
- Follow-up: the decision model's questions are part of the hash, so every Template shows
  "Not checked for conflicts yet" until someone saves it or clicks "Check now".

### 2026-12-15 — AF-560 — show a conflict in its file, and dismiss it

- Delivered: clicking a conflict opens its file, selects the text and scrolls to it, in the
  editor and the published view. Dismiss hides a conflict for everyone who manages the
  Template, until its quoted text is gone, and Undo brings it back.
- Changed: new table `template_check_dismissal` (migration `c4e9a1d7b635`). Each conflict in
  the check response has an `id` and `dismissed`. `POST` and `DELETE
  …/{template_key}/check/dismissals/{conflict_id}` exist for built-in and Organization
  Templates.
- Changed: a check for developers who change a platform rule is no longer planned.

### 2026-12-14 — AF-556 — review fixes

- Changed: when two saves come close together, the newer text keeps its check. Before, the
  first save's cleanup could remove it.
- Changed: deleting an Organization records its check key for deletion in the same
  transaction, so the key is deleted later if LiteLLM is down, and one created by a first
  check during the deletion is included.
- Changed: when a check can't be started, the panel says so, Retry starts it again and
  saving new text clears the message.
- Changed: a line that appears more than once in a file can be reported at each place.
- Changed: the Code Reviewer, Documentation Agent, Email Reminder, Jira Task Helper and Scrum
  Master name `NO_REPLY` as the only silent reply in `BOOT.md`, in their seed files and in
  migration `d3f8b1a6c274`.
- Migration: `a7d1f5c93e28` now creates both tables in their final form and replaces
  `f4c8e2d7a913`, which never shipped.

### 2026-12-14 — AF-556 — Organizations check their own Templates

- Delivered: checks when an Organization saves or publishes a Template, adds its own rules to
  a draft or applies a Template Update, `GET` and `POST
  /organizations/{organization_id}/templates/{template_key}/check` for people who manage
  Templates, and the same Conflict check panel in Organization settings.
- Changed: each Organization has its own LiteLLM key on its team, its checks appear as
  "Template checks" on its Costs page, and deleting the Organization deletes the key. Checks,
  built-in ones included, stop while OpenRouter's platform features are off.
- Changed: the default `BOOT.md` words its `NO_REPLY` line differently. The check warned
  about the old wording in 7 of 10 runs on untouched default text, and about the new one in
  none of 14.
- Follow-up: Organization Templates saved before this change show "Not checked for conflicts
  yet" until someone checks or edits them. Those that still have the old default `BOOT.md`
  line can get a warning about it.

### 2026-12-14 — AF-556 — built-in Templates are checked when they are saved

- Delivered: the `template_check` and `template_check_key` tables, its worker queue, `GET` and `POST
  /platform/templates/{template_key}/check`, and the Conflict check panel in the platform
  Template editor and published view.
- Changed: the first check creates a LiteLLM key limited to $20 per 30 days, and
  `DecisionService` can bill a key that belongs to no Agent. The default
  `USER.md` no longer tells Agents to ask instead of guessing, and the default `BOOT.md`
  names only `NO_REPLY`, because both lines conflicted with platform rules.
- Follow-up: built-in Templates published before this change show "Not checked for
  conflicts yet" until someone checks or edits them.
