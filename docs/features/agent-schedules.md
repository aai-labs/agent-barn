# Agent Schedules

## Read when

Read before changing an Agent's Schedules tab (in the Work group, gated on `activity.read`), the trigger server's `/agent-triggers/v1/schedules` routes, the `agent_schedule_snapshot` table, the noisy-schedule flag, editing a job's schedule, prompt, skills or tools, or a seed `boot.md` that creates scheduled jobs.

## Role in the system

Agents create their own scheduled jobs in their runtime: Hermes keeps them in `$HERMES_HOME/cron/jobs.json`, OpenClaw in its automations store. Agent Barn does not create, own or mirror them as its own records. Schedules gives people a view of those jobs and a way to stop noisy ones:

- list every job the Agent (and, on a Parent Agent, each live Bot) runs, with its last run and its last useful output;
- flag a job that runs often and mostly produces nothing, with the background wakes and spend found at its run times;
- pause, resume or remove a job.

The runtime stays the source of truth. A read goes to the pod's trigger server, and the API keeps the answer in `agent_schedule_snapshot`, which is both a 15-second cache and what a stopped Agent shows.

## Runtime contract

The trigger server (`api/domains/agents/scripts/agent-trigger-server.py`, Bearer the Agent's communication key) serves:

| Route | Hermes | OpenClaw |
| --- | --- | --- |
| `GET /agent-triggers/v1/schedules` | `GET /api/jobs?include_disabled=true`, run history from `cron/output/<job>/*.md` | `openclaw automations list --all --json`, `runs --id <job>` per job |
| `POST …/schedules/{id}/pause` and `/resume` | `POST /api/jobs/{id}/pause` and `/resume` | `automations disable` and `enable` |
| `DELETE …/schedules/{id}` | `DELETE /api/jobs/{id}` | `automations rm` |
| `PATCH …/schedules/{id}` (`schedule`, `prompt`, `timezone`, `skills`, `tools`) | `PATCH /api/jobs/{id}` with `schedule`, `prompt` and `skills`; `timezone` and `tools` are `409` | `automations edit <id> --cron <expr> [--tz <timezone, else the job's>]` or `--every <n><unit>`, `--message`, and `--tools <names>` or `--clear-tools`; `skills` is `409` |
| `GET /agent-triggers/v1/skills` | `GET /v1/skills` (installed skills: name, description, category) | an empty list: no per-job skills |
| `GET /agent-triggers/v1/tools` | an empty list: a job's tools are fixed at creation | `openclaw gateway call tools.catalog` (`--params {"agentId": <bot>}` for a Bot) |

- A job is the Agent's own when it belongs to the runtime identity the trigger server serves: a Hermes Bot's profile (`RUNTIME_API_URL` ending `/p/<bot>`) or the OpenClaw agent named by `RUNTIME_MODEL` (`main` for a Parent Agent with Bots, which also owns jobs with no `agentId`; the Bot id for a Bot; every job in a pod without Bots). Another identity's job is `404`.
- OpenClaw CLI calls run one at a time: each is a Node process of about 165 MiB beside a gateway that already holds most of the pod's 1 GiB, and four at once got the pod OOM-killed. A job's run history is read only when its `lastRunAtMs` moves on (never for a job that has not run), so a listing in steady state is one `list` call. The first listing after a pod starts reads each job's history in turn, about a second per job that has run, inside the API's 30 s proxy timeout for any realistic number of jobs.
- Platform jobs (name prefix `agentbarn-hook-`) are never listed. OpenClaw jobs declared in its config (`declarationKey`, such as the heartbeat and memory dreaming) are listed as built in and changing one is `409`. Resuming a finished Hermes one-shot is `409`.
- An OpenClaw job that runs a command without the approval check (a `stream` or `on-exit` schedule, or a `command` payload) is listed with `needs_approvals_off` when its Agent's command approval is Auto or Manual. The trigger server reads the modes from the pod's config overlay and answers `423` to a resume, which the API returns as `409` with the reason. The tab explains the pause and offers no Resume.
- Editing changes a job's schedule and prompt on both runtimes, and its skills (Hermes) or tool limit (OpenClaw), below. A schedule is `every <n>m|h|d` or a five-field cron expression of numbers, `*`, ranges, lists and steps, each in range; `ScheduleEdit` refuses anything else (`422`) before the pod. A prompt is at most 5,000 characters, Hermes' own cap, on both runtimes; a listed prompt may be longer (up to 20,000, as an OpenClaw Agent wrote it), and the form asks for it to be shortened before saving a change to it. Only an agent-turn job has a prompt (`prompt` is null for a script, heartbeat or review job), and giving one a prompt is `409`. An edit the runtime refuses (Hermes scans a prompt for injection) is `400`, as is a skill or tool the Agent has lost since the form read its list, with a message to edit again.
- Nobody types cron. The form (`web/src/features/agents/schedule-repeat.ts`) picks every few minutes or hours, every day, weekdays, or chosen days at a time in the viewer's own timezone, and the list reads schedules the same way ("Weekdays at 9:00 AM"). A schedule the picker cannot show (such as `*/15 8-18 * * 1-5`) is listed as it is and kept unless someone replaces it.
- Timezones differ by runtime. OpenClaw keeps one per job: the form sends the viewer's IANA zone as `timezone` with the cron, and the trigger server passes it as `--tz`. Without `--tz` OpenClaw would drop a job's zone, so an edit that names none passes the stored one again. Hermes has only an Agent-wide zone (`HERMES_TIMEZONE` or `timezone` in its `config.yaml`, which agent-farm sets neither of), so its jobs run on the pod's clock, UTC: the form converts the picked time and days to UTC at today's offset, and the trigger server refuses a `timezone` for Hermes (`409`). A Hermes job picked in a zone that changes its clocks runs an hour off after the change; only then does the form add a line saying so. The form never shows UTC or the zone's name: every time it shows is the viewer's own. A cron without a zone, on either runtime, is read as UTC.
- Skills and tools are each kept per job by one runtime only, so each is edited only there. A Hermes job attaches skills (`skills`; Hermes also reads the older single `skill`). On every run Hermes loads each attached skill's full instructions ahead of the job's prompt, as if the skill had been invoked, and a skill it can't find is skipped with a warning at the start of the run's reply (`cron/scheduler.py`, the cron prompt builder); the form searches the Agent's installed skills and the trigger server refuses a name the Agent does not have. Hermes fixes a job's tools when the job is created, so they are not editable. An OpenClaw job may be limited to some tools (`payload.toolsAllow`, `*` for every tool) but has no per-job skills; it uses the Agent's. The form lists the Agent's own tools from the Gateway's `tools.catalog` (`GET /agent-triggers/v1/tools`), under the catalog's headings; the platform's own tools (`agentbarn_task`, `agentbarn_workflow`) come first under "Tasks and workflows", in plain words, and are ticked when a job is first limited, since a job without them can't touch its Tasks or Workflows; other plugins' tools (connected MCP servers among them) go under "Other tools", since a plugin's heading is its internal id. A `404` for either list means the Agent's trigger server predates them, and the API answers `409` asking for a restart. OpenClaw stores any tool name without checking it, so the trigger server refuses a newly named tool the catalog lacks; one the job already has is kept even after the Agent loses it. Both apply only to a job that runs a prompt (`409` otherwise). A job limited away from a tool it needs fails; the form says so.
- Renaming, the model and delivery are not editable: renaming a seeded job would make the seed create the old name again, and the rest differ between the runtimes (Hermes takes a model only through its CLI).
- A run is useful unless its reply is empty, `NO_REPLY`, `[SILENT]` or `(No response generated)` on its first line. The last useful output is cut to 500 characters.

## Invariants

- **Pause is the runtime's own disabled state.** Both runtimes keep it in the job store on the Agent's volume, so it survives a restart and an update, and nothing at startup re-enables a job, with one exception: OpenClaw jobs that Agent Barn itself paused because of [command approval](../architecture/runtime-and-deployment.md) resume when the Agent returns to Off. A job a person had paused stays paused.
- **Remove is remembered by name.** Removing a job first writes its name to `REMOVED-SCHEDULES.md` (the Agent's workspace, or a Hermes Bot's profile home), then deletes the job. If the name cannot be written, nothing is deleted and the request fails, because a deleted job without its name would be created again on the next start.
- **Seeds respect both.** A seed `boot.md` that creates jobs lists them including paused ones first, leaves a paused job paused, and skips any name in `REMOVED-SCHEDULES.md`. Migration `6e64d8c7b7d7` publishes that paragraph as the next version of the predefined templates on existing installs.
- **Snapshots are a cache, not a copy.** A running Agent's snapshot younger than `SNAPSHOT_TTL` (15 s) is served as is; otherwise the pod is read and the snapshot replaced. When the pod cannot be reached the last snapshot is returned marked stale; with none the requested Agent is `503` and a Bot is an empty stale source. A stopped Agent always shows its last snapshot, stale. A change refreshes the snapshot straight away.
- **Noisy is evidence, not proof.** Over `NOISY_WINDOW` (7 days), a job with at least `NOISY_MIN_RUNS` finished runs of which `NOISY_SILENT_SHARE` or more said nothing is noisy. A failed run (Hermes titles its output `(FAILED)`; OpenClaw records `status: error`) is counted in `failed_runs`, never as silent, and is left out of the noisy share. Background wakes from [Agent Activity](agent-activity.md) are matched to runs when the wake overlaps the run time within `RUN_WAKE_MARGIN`, each wake to at most one run; their count and spend are shown beside the flag.

## Authorization

- Listing needs `activity.read` on the Agent, through `AgentAuthorization`. On a Parent Agent, each live Bot's jobs are included only when the caller also has `activity.read` on that Bot.
- Spend beside the noisy flag needs `cost.read`; without it the spend is null and the rest is shown.
- Pause, resume, remove and edit need `agent.update` on the Agent that owns the job; a Bot's job is changed through the Bot's own route. A stopped Agent's jobs cannot be changed (`409`).
- A row's `can_manage` is true only when the owner is running, the caller holds `agent.update` on it, and the job is not built in.

## Boundaries

Agents own the pod, the trigger server and `KubernetesClient.proxy_to_agent`. Activity owns the wake grouping and lends `ActivityService.background_wakes`; Schedules reads it and writes nothing there. Schedules owns only `agent_schedule_snapshot` and the read shape built from it.

## Known gaps

- The noisy flag matches by time, not identity. A background wake near a run may have been something else, such as a webhook or another job.
- Whether a seed honours the paused state and the removed list is up to the model following `boot.md`; the runtime does not enforce it.
- An Agent without its `boot.md` paragraph (a custom template not republished, or an Agent still on a platform template version from before `6e64d8c7b7d7`) may re-create a removed job on start, or create an active copy of a paused one. The paused job itself stays paused.

## Source map

| Area | Path |
| --- | --- |
| Trigger server routes | `../../api/domains/agents/scripts/agent-trigger-server.py` |
| Domain | `../../api/domains/agent_schedules/` |
| Background wakes | `../../api/domains/activity/repository.py`, `../../api/domains/activity/service.py` |
| Migrations | `../../api/migrations/versions/45d01cdfea6f_agent_schedule_snapshots.py`, `../../api/migrations/versions/6e64d8c7b7d7_platform_templates_keep_paused_schedules.py` |
| Seeds | `../../api/domains/templates/predefined/seeds/*/boot.md` |
| UI | `../../web/src/features/agents/components/agent-schedules.tsx`, `../../web/src/features/agents/hooks/use-agent-schedules.ts`, `../../web/src/features/agents/schedule-repeat.ts` |
