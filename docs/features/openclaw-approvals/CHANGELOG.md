# OpenClaw command approvals — change log

Status: Active
Epic: [AF-444](https://aai-labs.atlassian.net/browse/AF-444)
Related context: [`../agents.md`](../agents.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../agent-bots.md`](../agent-bots.md), [`../agent-workflows.md`](../agent-workflows.md)

## Current state

- Delivered: OpenClaw Agents and Bots have the Auto, Manual and Off modes. Off runs commands. An always-blocked list applies in every mode. Existing OpenClaw Agents are on Off.
- In transition: Auto and Manual refuse every command, including commands of scheduled runs and Workflow steps, because nothing can approve one yet. New OpenClaw Agents start on Auto, so they run no commands until they are switched to Off or the next slices land.
- Next:
  1. Close the ways around the check: OpenClaw's own config, plugins and schedules, typing into an open shell, and scheduled jobs that run a command without a tool call.
  2. Auto: a model decides whether a command runs, asks or is refused.
  3. Asking in Web Chat and Email, then Telegram, Slack and Discord, then Teams and WhatsApp.
  4. Workflow steps.
- Blockers: answering while a turn waits has not been tried live in Slack, Discord, Teams or WhatsApp.

## Changes

### 2026-12-22 — AF-444 — Modes, always-blocked list and migration

- Delivered: the `agentbarn-approvals` plugin decides each `exec` command from the Agent's own mode and refuses with a reason the Agent can repeat. Each OpenClaw Bot has its own mode, whatever its Parent Agent uses.
- Changed (API): create, update and Bot creation accept every mode for OpenClaw, and reads report the stored one. Copying a Parent Agent's change to or from Manual to its Bots stays Hermes-only.
- Changed (schema): migration `c5e81f3a7d42` sets existing OpenClaw Agents and Bots to `off`; its downgrade sets `auto`.
- Changed (restore points): the configuration manifest is version 3. An older OpenClaw manifest replays as `off`; version 2 stays replayable.
- Changed (UI): the choice appears for OpenClaw when hiring, adding a Bot, setting up a first Agent and in settings. Overview and the restore point comparison show the real mode.
