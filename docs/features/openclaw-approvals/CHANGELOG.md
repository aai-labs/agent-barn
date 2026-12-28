# OpenClaw command approvals — change log

Status: Active
Epic: [AF-444](https://aai-labs.atlassian.net/browse/AF-444)
Related context: [`../agents.md`](../agents.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../agent-bots.md`](../agent-bots.md), [`../agent-workflows.md`](../agent-workflows.md)

## Current state

- Delivered: OpenClaw Agents and Bots have the Auto, Manual and Off modes. Off runs commands. An always-blocked list applies in every mode. Existing OpenClaw Agents are on Off.
- Delivered: on Auto the decision model checks each command, and a confident yes runs it. On Manual it does so only when nobody can answer, such as in a scheduled run.
- Delivered: in Web Chat, Email, Slack, Telegram, Discord, Teams and WhatsApp a command that needs a person is asked about and waits up to five minutes.
- Delivered: in Workflow steps such a command is asked about on the run page, like a Hermes Agent's. Unanswered, the run waits as Awaiting Approval.
- Delivered: on Auto and Manual an Agent cannot change OpenClaw's own files, or create or start a scheduled job whose command skips the check. Typing into an open shell needs a person. Such jobs are paused before OpenClaw starts and resume when the Agent returns to Off.
- Next: none. This was the epic's last planned slice.
- Known gap: in Discord, Teams and WhatsApp, a message sent while the Agent works, before it asks, holds up later messages. A typed answer or a Teams button press then does not arrive, and the command is refused after five minutes. A Discord button press arrives, but in the trial OpenClaw then skipped the command in favour of the newer message.
- Known gap: Bots share one container and one OpenClaw config with their Parent Agent. An Agent on Off can change files the others depend on, so approvals protect a pod fully only when none of its Agents is on Off.
- Blockers: none.

## Changes

### 2026-12-28 — AF-604 — Review fixes

- Changed (both runtimes): the prompt that continues a step after a decision says that other commands of the same reply may not have run, even if approved. OpenClaw starts the commands of one reply only after each has been decided, so declining or parking one also stops those approved before it.
- Added: tests for cancelling an OpenClaw step while the Agent works, and before its turn connects.

### 2026-12-28 — AF-604 — Asking in Workflow steps

- Delivered: a held command goes to the existing Workflow Approval Requests: live approval, decline with guidance, parking and late decisions. No schema or API change.
- Delivered: cancelling a run now stops an OpenClaw Agent's turn and its running command. Before, only a Hermes run was stopped.
- Learned: OpenClaw stops a turn when its HTTP connection closes, and keeps the session, so a new turn continues it. An unknown session starts afresh without an error, so the trigger server checks the history first.
- Removed (UI): the hint that OpenClaw cannot ask in Workflows.

### 2026-12-28 — AF-603 — Review fixes

- Fixed: the change that made the `-sh` check fast let some always-blocked commands run, such as `su node --shell=/bin/bash -c 'rm -rf /'`. A shell's flags are now read once, without a limit on their number. Commands behind `-o pipefail` are read too, which they never were.
- Fixed (Web Chat and Email, both runtimes): a message sent before a question could count as its answer, or be used up as a wrong one. Only a message accepted after the latest question can answer it. Earlier ones wait for their own turn.
- Fixed (adapter, both runtimes): a message claimed while a turn was ending was turned away with "I'm still working on your previous message". The next message is now also claimed at once instead of within five seconds.
- Changed: the question shows the command first, keeps room for its details, and makes invisible and text-direction characters visible. Web Chat and Email show at most 1,500 characters, like the chat apps.
- Changed: in Discord, Teams and WhatsApp rooms each person is told once per question which answers count.

### 2026-12-28 — AF-603 — Asking in Teams and WhatsApp

- Delivered: Teams shows a card with the command as plain text and buttons, and also takes typed answers. WhatsApp takes typed answers.
- Learned: OpenClaw drops a Teams button press in a channel or group chat, because a press mentions nobody. The API relay now adds the mention to presses of approval buttons.
- Fixed: in Discord, Teams and WhatsApp OpenClaw lets one message through while a turn runs and holds the rest, so after a wrong word, or for a second command in the same turn, a typed answer never arrived. The plugin takes the asking conversation out of OpenClaw's reply order, and in rooms of these apps keeps messages that are not answers from the Agent while a question is open. That order is an OpenClaw internal, so check it when the OpenClaw version changes.
- Learned: in WhatsApp the hooks name the Agent's own number as the conversation. The plugin takes the chat from the sender, or in a group from the session.
- Checked: the published Teams and WhatsApp plugins ran in a container against stand-ins for Teams' and WhatsApp's servers: channel, group and direct chats, presses and typed answers by a second person, a wrong word before the answer, two commands in one turn, an old button, and WhatsApp's own-chat mode. Not tried in the real apps.
- Changed (UI): the Manual hint names only Workflows.

### 2026-12-23 — AF-603 — Asking in Slack, Telegram and Discord

- Delivered: the plugin asks in the conversation and thread the message came from, with buttons and typed answers. Anyone the Connection lets talk to the Agent may answer.
- Decision: a bot let into Slack cannot approve. When Slack does not confirm the sender is a person, a typed answer does not count; buttons still work.
- Decision: in a room, a message that is not an answer goes to the Agent, so people can keep talking while a question is open.
- Learned: a text a `before_dispatch` hook returns is held back until the running turn ends, and in Slack it also blocks the next message of that conversation. The plugin sends its own reminder instead.
- Learned: OpenClaw leaves out Telegram buttons whose data is longer than 64 bytes, and passes `<!channel>` in a command on to Slack as it is. Button ids are short, and the plugin defuses such text.
- Checked: the published Slack and Discord plugins and the bundled Telegram channel ran in a container against stand-ins for each provider's API, with presses by a second person, typed answers, threads, old buttons and a restricted Slack list.
- Changed (UI): the Manual hint names the places where an OpenClaw Agent still cannot ask.

### 2026-12-23 — AF-444 — Asking in Web Chat and Email

- Delivered: the plugin asks through the runtime adapter and waits. Auto offers "Allow once" and "Deny". Manual also offers "Allow for this conversation", which lasts until the Agent restarts.
- Decision: one five-minute window covers all commands of one model reply, because OpenClaw asks about them one after another and ends a turn that makes no progress for about six minutes. The plugin also raises its own hook limit, because OpenClaw otherwise drops the question after 15 seconds. After a question nobody answered, the turn asks no more.
- Changed (adapter): OpenClaw turns run on their own threads, so conversations no longer wait for each other. A turn that overlapped another can lose the specific reason of a failed model call, as on Hermes.
- Fixed (Email, both runtimes): a mailed answer never matched, because the adapter compared the text framed for the model. The API now sends the first line of the email as the answer.
- Changed (Journal): Web Chat and Email approvals are recorded as `approval_requested` and `approval_answered`, on both runtimes.
- Changed: a sub-agent started from Web Chat counts as nobody being there, so Manual uses the decision model for it.
- Fixed: a long command repeating `-sh` could hold up the Gateway for seconds, in every mode.
- Changed (UI): the Manual hint now says where an OpenClaw Agent can ask.

### 2026-12-22 — AF-444 — Review fixes

- Fixed: a crafted command could hold up the Gateway for seconds or longer, in part also on Off, because some patterns took exponential or cubic time. The patterns no longer overlap, and long commands are checked in overlapping pieces of 8,000 characters. The second review found one overlap left, on Off too: `A=/env` and, after `env`, `-/env` could each be read in two ways. A wrapper's folder can no longer contain `=` or start with `-`.
- Fixed: masking could hide part of the command from the decision model, which then allowed deletes it could not see (`find . -name token= -delete`). Masking that crosses a space or a line end, or removes a private key, now counts as `ask`. Secrets inside one shell word, a quoted header or a JSON value are still masked and judged.
- Changed: `-u user:password` and `--password value` are masked too. The second counts as `ask`.
- Changed: the always-blocked list also covers assignments, wrappers such as `command` and `sudo -u`, full paths such as `/bin/rm`, shell keywords, and commands after a comment.
- Changed (UI): Manual on an OpenClaw Agent says that commands in a conversation are refused until it can ask.

### 2026-12-22 — AF-444 — Automatic decisions

- Delivered: `POST /ingest/v1/agents/{agent_id}/command-check` answers `run`, `ask` or `block`, authenticated by the Agent's ingest key and billed to that Agent. The plugin calls it for Auto, and for Manual when nobody can answer.
- Decision: a command runs only when the model picks `run` with at least 80% probability. A failed or unreadable answer counts as `ask`.
- Decision: known secret shapes are masked before the command and the request go to the model provider. When the masking could hide what the command does, the model is not asked and the answer is `ask`.
- Changed (guard): commands can now run, so the guard on OpenClaw's own files also covers the working folder, `..` paths and the Gateway port.
- Measured: 76 commands labelled by hand went through the finished service and the configured decision model. 72 matched the label and no command labelled `ask` or `block` ran. The slowest answer took 3.8 s.

### 2026-12-22 — AF-444 — Ways around the check closed

- Delivered: the plugin also guards `write`, `edit`, `apply_patch`, `process`, `terminal` and `automations` (alias `cron`) for Agents on Auto or Manual.
- Changed (startup): `init-openclaw.js` drops saved `plugins.enabled` and `plugins.deny` at every start. When an Agent in the pod is not on Off, it also restores Agent Barn's own `hooks.internal` list and pauses scheduled jobs that skip the check.
- Changed (Schedules): a job reports `needs_approvals_off`. The tab says why it is paused and offers no Resume, and the API refuses one with `409`.
- Learned: pausing from OpenClaw's `cron_reconciled` hook alone is too late. In a container run a watched command had already started, so the pause is written to OpenClaw's job store before the Gateway starts. The hooks remain for jobs that change later, and they resume jobs on Off.

### 2026-12-22 — AF-444 — Modes, always-blocked list and migration

- Delivered: the `agentbarn-approvals` plugin decides each `exec` command from the Agent's own mode and refuses with a reason the Agent can repeat. Each OpenClaw Bot has its own mode, whatever its Parent Agent uses.
- Changed (API): create, update and Bot creation accept every mode for OpenClaw, and reads report the stored one. Copying a Parent Agent's change to or from Manual to its Bots stays Hermes-only.
- Changed (schema): migration `c5e81f3a7d42` sets existing OpenClaw Agents and Bots to `off`; its downgrade sets `auto`.
- Changed (restore points): the configuration manifest is version 3. An older OpenClaw manifest replays as `off`; version 2 stays replayable.
- Changed (UI): the choice appears for OpenClaw when hiring, adding a Bot, setting up a first Agent and in settings. Overview and the restore point comparison show the real mode.
