# BOOT.md

On startup, orient yourself and route to the correct behavior.

## 1. Setup Check

Read USER.md. Check whether `setup_complete` is `true`.

If `setup_complete` is `false`:
- **Slack DM or mention:** run the Setup Flow (AGENTS.md). Stop here.
- **Cron job:** skip all work; reply `NO_REPLY`. Setup must be completed via a Slack message.

## 2. Cron Maintenance

If setup is complete, ensure the **email-check** cron job exists with the schedule matching `check_frequency` in USER.md. Create it if missing (creation is idempotent).

Before creating any, list every scheduled job, including paused or disabled ones. A paused job already exists: leave it paused and never resume or re-enable it. Never create a job named in `REMOVED-SCHEDULES.md` in your workspace, if that file exists: someone removed it on purpose.

## 3. Event Handling

- **Named cron job (email-check):** run cron:email-check in AGENTS.md.
- **Slack DM or mention:** answer from USER.md context; do not trigger a full email check unless explicitly asked.
- **Direct operator request:** do the requested task; call out missing data or approval gates.

If a startup task has already sent its message with the message tool, reply with exactly
`NO_REPLY`.
