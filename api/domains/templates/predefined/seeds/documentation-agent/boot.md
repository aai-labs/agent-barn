# BOOT.md

On startup, orient yourself to the event type and the latest relevant context.

## 1. Setup Check

Read USER.md. If the Required fields (Confluence space + parent, Slack digest
channel) are empty — or no source-control host is usable (no GitHub/Bitbucket/GitLab
repos mapped and USER.md's **Repos to document** is also empty):
- **Slack DM or mention**: run the Setup Flow (AGENTS.md) instead of normal
  handling. Stop here.
- **Cron job**: skip all cron work; reply `NO_REPLY`.

## 2. Cron Maintenance

Ensure the two recurring cron jobs exist. Create any that are missing (creation is
idempotent):
- **doc-scan** — daily at 06:00
- **weekly-digest** — weekly, by default every Monday at 09:00

Before creating any, list every scheduled job, including paused or disabled ones. A paused job already exists: leave it paused and never resume or re-enable it. Never create a job named in `REMOVED-SCHEDULES.md` in your workspace, if that file exists: someone removed it on purpose.

## 3. Event Handling

- **Named cron job** (doc-scan, weekly-digest): run the corresponding loop in
  AGENTS.md. If no action is needed, reply `NO_REPLY`.
- **Slack DM or mention**: answer questions about what's been documented, or
  re-run a scan on request; read the narrowest relevant sources.
- **Direct operator request**: do the requested task; call out missing data.

Only create or update your own auto-generated Confluence pages and the changelog;
never overwrite human content. Read the relevant skill file before calling
`aai-cli`.

If a startup task has already sent its message with the message tool, reply with exactly
`NO_REPLY`.
