# OpenClaw command approvals — change log

Status: Active
Epic: [AF-444](https://aai-labs.atlassian.net/browse/AF-444)
Related context: [`../agents.md`](../agents.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../agent-bots.md`](../agent-bots.md), [`../agent-workflows.md`](../agent-workflows.md)

## Current state

- Delivered: OpenClaw Agents and Bots have the Auto, Manual and Off modes. Off runs commands. An always-blocked list applies in every mode. Existing OpenClaw Agents are on Off.
- In transition: Auto and Manual refuse every command, including commands of scheduled runs and Workflow steps, because nothing can approve one yet. New OpenClaw Agents start on Auto, so they run no commands until they are switched to Off or the next slices land.
- Delivered: on Auto and Manual an Agent cannot change OpenClaw's own files, create or start a scheduled job whose command skips the check, or type into an open shell. Such jobs are paused before OpenClaw starts and resume when the Agent returns to Off.
- Next:
  1. Auto: a model decides whether a command runs, asks or is refused.
  2. Asking in Web Chat and Email, then Telegram, Slack and Discord, then Teams and WhatsApp.
  3. Workflow steps.
- Known gap: Bots share one container and one OpenClaw config with their Parent Agent. An Agent on Off can change files the others depend on, so approvals protect a pod fully only when none of its Agents is on Off.
- Blockers: answering while a turn waits has not been tried live in Slack, Discord, Teams or WhatsApp.

## Changes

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
