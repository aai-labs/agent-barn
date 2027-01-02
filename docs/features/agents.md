# Agents

The Home page shows a single first-Agent panel when the user's visible team is empty,
with example use cases and direct ready-made/custom hiring choices. Once
Agents exist, Home shows the Agent grid, its hire tile and a **Hire agent** button
beside the "Your team" heading. Home is the only place hiring starts; the navigation
has no hire action of its own.

## Hiring choices

For active Trial Organizations, general **Hire agent** entry points offer
**Ready-made assistant** and **Build your own**, including after onboarding is
complete and when the Organization already has Agents. Neither option is preselected; **Continue** requires an explicit choice. The empty dashboard's two explicit buttons open their respective setup
directly after the capacity check, without asking the user to choose again.
Ready-made hiring is offered only while the Organization is on a trial. For ordinary
Organizations, including after a trial ends, every hiring entry point opens
**Build your own agent** directly, and the empty dashboard shows only that action.
Existing ready-made Agents and their Telegram linking remain available after a trial ends.
Opening or cancelling the chooser or ready-made confirmation creates nothing.
Build your own opens the existing runtime/template/model/Skill form. Ready-made
first explains the assistant's purpose, General Purpose Template, Hermes runtime,
and Organization default model. Only **Hire assistant** creates and starts a new
Agent with automatic command approval, even when the Organization already has
Agents. Both paths use ordinary scoped Agent create/start APIs and retain their
validation and Agent authorization. A failed start retries the newly created Agent
within the same dialog.
The hiring modal and onboarding share the same Hermes/OpenClaw segmented runtime
control, including keyboard selection and disabled behavior during submission.
Build your own also offers a **CPU & memory** choice, with the default preselected,
to Owners and Admins of an Organization the platform lets choose an
[Agent Size](agent-sizes.md#organization-choice); everyone else hires on the default
without being asked.

The ready-made path creates its Agent Barn Telegram Connection before startup,
then reuses onboarding's Telegram preparation, QR code, link-status polling,
expiry recovery, and completion screens inside a dashboard dialog. Retrying setup
retains the created Agent and reads existing Connections before creating one, so a
lost Connection response does not duplicate it. Setup reads the Agent's current
status before starting and skips start when it is already running, including after
a lost start response. Telegram is optional: users can
skip linking and go directly to Web Chat. This path does not reopen or modify
onboarding completion.

The Agent detail page shows **Finish connecting Telegram** for an enabled Agent
Barn Telegram Connection with no linked accounts, including after a refresh or a
closed setup dialog. Members with `agent.update` can reopen the same QR/linking
screen using **Connect Telegram**. This links the existing Connection and never
creates or starts an Agent. A stopped Agent must first be started through its
lifecycle controls; linked Connections do not show the reminder. Skipping returns
to the detail page's Web Chat tab.

Before setup begins, a Trial Organization's current read must succeed. Its
`trial_agent_limit_reached` flag reports creation capacity across non-deleted Agents,
including stopped Agents and ones hidden from this member; it exposes neither their
identities nor an unfiltered Agent count. When full, both choices stay visible and
disabled, with the limit explained and **View your agents** as the action. The notice
states that deleting an Agent frees a slot and stopping one does not. A failed capacity
check offers retry and keeps both choices disabled. Creation still enforces the quota
under the existing database lock, including when capacity changes after the check.
Creating or deleting an Agent invalidates the Organization read as well as Agent lists.

Any other Organization goes straight to the hiring form, unless its read's
`agent_limit_reached` flag (counted the same way, against the Agent limit in force)
says it already has all its Agents; then the dialog says so instead of showing the form.

## Messaging connection choices

The general Messaging picker offers users' own Telegram bots and other supported
platforms. Agent Barn Telegram is reserved for ready-made setup and is excluded
from this picker; existing shared-bot Connections can still be managed and linked.
An Agent has one Telegram adapter, so either Telegram Connection type hides
Telegram from the add picker, including when disabled. Deleting the existing
Connection frees that choice. The API/database independently reject conflicting
Telegram types; picker filtering does not replace that enforcement.

## Read when

Read before changing agent creation, Agent Access Roles, explicit Agent Access assignments, Agent General Access, lifecycle, runtime or platform selection, template pinning, Agent Template Overrides, model selection, skill assignment, credentials, logs, health, Agent Restore Points, or Kubernetes resources.

## Role in the system

An Agent is the central execution aggregate. It connects organization tenancy, an exact active shared Template or Agent Template Override version, Skills, tool Integrations, one Runtime deployment, telemetry, and LiteLLM identity. Communication Connection configuration is a separate Agent-subordinate Communications aggregate; transport follows the [fixed Platform contract](../architecture/runtime-and-deployment.md#platform-plugin-boundary).

## Invariants

- Every Agent belongs to one Organization and pins an exact active shared Template Version or Agent Template Override Version. The Organization owns the Agent; creator identity is immutable provenance rather than ownership.
- Human Agent creation atomically records creator provenance and explicit Agent Owner access for the creator.
- Organization Owner/Admin have implicit Agent Owner authority over every Agent. An Organization Member requires explicit Agent Access, applicable Agent General Access, or both; inaccessible and cross-Organization Agents are concealed with 404.
- The locked Agent Viewer role grants read, activity, cost, and [Task](agent-tasks.md) access; Agent Editor adds configuration, lifecycle, Skill assignment, and credential management; Agent Owner adds deletion, access management, and Agent Memory management. Start and stop share the single `agent.lifecycle.manage` Permission because lifecycle authority is granted as one capability; current Agent state determines which transition is available.
- Agent Memory is opt-in and its setting is exposed as `memory_enabled` on Agent reads. Opted-in starts configure automatic Hindsight recall and retain alongside native runtime memory. See [`Agent Memory`](agent-memory.md) for its permissions and sharing contract.
- Any effective role containing access-management Permission may replace the Agent's full share settings: Agent General Access plus the complete explicit Agent Access assignment list. Creator provenance is immutable but is not a separate authorization source.
- Explicit Agent Access is granted only to accepted Organization Members in the same Organization. Pending invitees and cross-Organization users are ineligible; removing a Membership cascades its access rows.
- Agent General Access is an Agent-level setting: Restricted or All Organization Members with one Agent Access Role. It applies only to accepted Memberships and is additive with explicit Agent Access; removing one source leaves the other source intact.
- Agent read DTOs expose current effective Agent-related Permission keys. The UI uses those keys for lifecycle, configuration, secret, activity, cost, and deletion controls rather than deriving Agent authority from either role family; mutations independently reauthorize and validate current state. AF-150 does not expose access-management UI.
- Runtime and Platform are independent. An Agent may own zero or many Communication Connections, with at most one active Connection per Platform. Transport ownership follows the [fixed Platform contract](../architecture/runtime-and-deployment.md#platform-plugin-boundary); enabled runtime-owned Connections are projected at startup for both Hermes and OpenClaw.
- Agent Webhooks are Agent-subordinate machine-ingress resources, separate from Platforms and Communication Connections. Their configuration follows Agent read/update/secret authority, while invocation content follows activity-read authority. See [`agent-webhooks.md`](agent-webhooks.md).
- The Dashboard Web Chat composer accepts new messages only while the Agent is `RUNNING` and its health status is `ok` (shown as Working). A thread remains visibly awaiting a reply while its latest durable inbound Communication Delivery is `PENDING` or `PROCESSING`, so the working indicator survives tab navigation and page remounts until an outbound reply arrives or the user stops generation. Stop is durable and suppresses late replies for both runtimes; neither pinned runtime currently exposes a proven abort handle for this chat-completions path, so the product does not promise compute interruption. A Web Chat message that is a command-approval prompt exposes its `approval` (identity, command and offered choices), read from its outbound delivery, and renders one button per offered choice; clicking one sends that choice with the `approval_id` it answers. Answering requires the same Agent update permission as any send, and the buttons are not shown without it. A stored approval that no longer validates is omitted rather than failing the thread.
- Command approval has three modes on both runtimes, stored as `approval_mode`: `auto` (the default for a new Agent), `manual` and `off`. Hermes maps them onto its own approval policy. On OpenClaw the `agentbarn-approvals` plugin applies them: `off` runs commands; `auto` lets the platform's decision model judge each one; `manual` leaves it to a person and uses the model only when nobody can answer. A command that needs a person is asked about in the conversation it came from (Web Chat, Email, Slack, Telegram, Discord, Teams or WhatsApp), and waits up to five minutes for an answer: `auto` offers `once` and `deny`, and `manual` also offers `session`, which allows every later command in that conversation until the Agent restarts. Anyone the Connection lets talk to the Agent there may answer; bots in Slack, Telegram and Discord may not. In a Workflow step the question goes to the run page instead, where approving runs that one command ([OpenClaw steps](agent-workflows.md#openclaw-steps)). `auto` and `manual` also keep the Agent from changing OpenClaw's own files or scheduling a command that skips the check, and typing into an open shell needs a person. In every mode the plugin refuses commands on its always-blocked list. OpenClaw Agents that existed before the modes applied to OpenClaw were moved to `off`, which is how they already behaved. Changing the mode needs `agent.update` and takes effect at the next start. The [runtime contract](../architecture/runtime-and-deployment.md) describes both mappings.
- The turn limit is Hermes-only. `max_turns` caps how many turns one run may take before the runtime stops it; null follows the platform default, `HERMES_DEFAULT_MAX_TURNS` in the Hermes builder, which reads expose as `effective_max_turns` next to the Agent's own `max_turns`. The value is bounded (1 to 500). Create, update, and template selection reject a value for an OpenClaw Agent (HTTP 400), and reads report null for OpenClaw regardless of the stored value. Sending `max_turns: null` on update returns the Agent to the default, as `model: null` does for the model. A change takes effect at the next start, like every other runtime setting.
- Answering a Hermes approval prompt with `always` is permanent: the pattern is retained across Agent restarts and is not re-prompted. It covers the whole category of command, not the one command shown. Manual mode ignores these grants and asks for every flagged command, offering only `once` and `deny`; the grants return when the Agent leaves manual mode, and removing one is permanent. Scheduled and heartbeat runs have no one to prompt, so a dangerous command reached from cron or the heartbeat is denied rather than parked; a `BOOT.md` command is parked until it times out, so startup work should avoid flagged commands. See [`../architecture/runtime-and-deployment.md`](../architecture/runtime-and-deployment.md).
- The Agent's settings list those `always` grants in their own "Allowed commands" section, under Safety, and revoke them one at a time. They live only in the running pod, in the Hermes `command_allowlist` of the Agent and of each of its Bots, which share one list, so they are read and changed through the in-pod trigger server (`GET /agent-triggers/v1/command-approvals`, `POST …/command-approvals/revoke`) behind `GET /organizations/{organization_id}/agents/{agent_id}/command-approvals` and `POST …/command-approvals/revoke` with `{"pattern"}`. Both answer `409` for an OpenClaw Agent, a Bot (its grants are its Parent Agent's), or an Agent that is not running; revoking a pattern the Agent does not hold is `404`. Listing needs `agent.read`; revoking needs `agent.update` and `agent.lifecycle.manage`, because Hermes keeps its grants in memory once loaded and only drops a removed one when it restarts, so a revoke removes the pattern from every profile and then restarts the Agent, both under the Agent's lifecycle lock. While another lifecycle operation holds that lock, a revoke answers `409` and changes nothing, since that operation may leave Hermes running with the pattern in memory. A grant answered in the moment between the removal and the restart can survive it; it shows in the list again and can be revoked again.
- Persisted lifecycle states are `STOPPED`, `RUNNING`, and `ERROR`.
- A provisioning failure is normalized before it is persisted or returned. Every failed start is classified into one bounded category (quota exhaustion, cluster RBAC denial, rejected manifest, unreachable cluster, a model no longer available to the Organization, a runtime that crashed, a managed update that could not be rolled back, or an unclassified failure) whose user-facing copy is a property of that category, not of the cluster's text. That copy states what the reader can do: a failure only an administrator can clear says so, and one worth retrying says to try again. Image-pull and retryable container-configuration failures remain Kubernetes observations rather than persisted provisioning failures: Kubernetes accepts a Deployment naming an image that cannot be pulled and fails it later on the pod, which the health surface reports, while each resource creation resolves a leftover-object 409 by reading the existing object. For provisioned or ready integration generations, detail and health reads can reconcile an actual runtime exit (`CrashLoopBackOff` or a Failed pod with a terminated runtime container) into a durable failure, worded as a crash, under the lifecycle lock. Image-pull and container-configuration retries remain provisioned/unverified and keep their deployment. Agents without integration bindings retain their existing health-only reporting. See the [integration readiness and recovery contract](integrations.md#restart-and-recovery). Raw Kubernetes text never reaches a client: the only variable part is a bounded `detail` rebuilt from allowlisted resource names and quantities in a complete quota format. Quota names and unfamiliar formats are omitted; stored details must match the same category-specific grammar, so credentials, Secret values, tokens, and kubeconfig content cannot be exposed. The full exception stays in the API logs.
- Agent read DTOs expose the normalized failure as `last_error` while the Agent is in `ERROR`, and a failed start or restart — including the start that follows hiring — returns the same shape as its error body, so a client never has to derive the cause from a status code. Both are rebuilt from the stored category at read time rather than trusted from storage, so a row written before this contract existed reports an unclassified failure instead of its unsanitized text. `last_error` is subject to the same Agent Access rules as the rest of the Agent read.
- An Agent's model is either inherited or overridden. An empty `model` means the Agent follows its Organization's default runtime model, resolved at every start; a non-empty `model` is an explicit override that no default change touches. Agent read DTOs expose `model_source` and the resolved `effective_model` so no client re-derives this. Sending `model: null` on update clears an override and returns the Agent to the default. See [`agent-settings.md`](agent-settings.md).
- A running top-level Agent reports `update_available` when its image differs from the platform target or it lacks a required or recommended [runtime change](../architecture/runtime-and-deployment.md#runtime-versions). The banner and desktop notice list missing summaries from `runtime_changes`. Any required entry makes the notice prominent without forcing an update. Passive entries apply on the next start without a prompt. Pods started before version recording show the offer until their next start. Stopped Agents, errored Agents and Bots never offer a separate update. The signal is advisory. Template and Skill updates have their own controls.
- Full Agent reads and lists report `restart_required` when `restart_reasons` is nonempty. Running Agents can report `model`, `size`, `browser`, `listen_in_tools` and `mcp_servers`, in that order. The first four use the existing pending fields. The last compares the started and currently effective [MCP server identifiers](mcp-servers.md). Reverting to the running settings clears the corresponding reasons. These reasons are independent of platform updates. A Bot restarts through its parent. Lightweight summaries retain their existing shape.
- An Agent's [Agent Size](agent-sizes.md) is read at every start. Choosing another one (`PUT .../agents/{id}/agent-size`, Owners and Admins only) is accepted while the Agent runs, never stops or restarts it, and takes effect at its next start; until then `pending_size` is true, because `running_resources` records what the running pod was given. Choosing the default stores no size, so the Agent follows the default wherever it moves. See [`../architecture/runtime-and-deployment.md`](../architecture/runtime-and-deployment.md).
- A running OpenClaw Agent reports when its AGENTS.md is too long for OpenClaw to read whole. Start records the length of the AGENTS.md the pod was given, the Template's own plus every appended platform section, in `running_agents_md_chars`, and stop clears it. `agents_md_over_limit` (`{characters, limit}`) is set only while the Agent runs on OpenClaw and that length is over OpenClaw's per-file bootstrap limit, past which OpenClaw keeps the beginning and end and only a summary of the middle. The Agent page shows it as a warning above every section, with a link to the Agent's Template for people who can edit the Agent; it clears at the first start whose AGENTS.md fits. Agents running before the length was first recorded report nothing until their next start. Hermes sizes its own limit from the model's context window, so a Hermes Agent never reports it. See [`../architecture/runtime-and-deployment.md`](../architecture/runtime-and-deployment.md).
- Among the sections Agent Barn adds to every Agent's AGENTS.md is a "Platform rules" block: where the Agent's own text (its Role, SOUL or other Template text) says otherwise, the added sections win. Two things stay with the Agent's own text: what its job is, and how to use a custom API.
- Every Agent's AGENTS.md carries the platform's "Working with people" block, whatever its Template: write for the reader and keep schedule expressions, logs and internal instructions out of chat; ask one focused question or state the assumption, never a list of questions, except the short list a Template's first-time setup steps give, sent once in one message; never ask for or accept a credential in chat, tell someone who pasted one to revoke it, and send them to the Agent's own Integrations settings, `{web_app_url}/dashboard/{organization}/agents/{agent}/configuration?section=keys`, which Bots get with their own id. Its long-work rule (summary in chat, full answer as a file) is included only when the Agent can send a file, and names only the way it has: an attachment in a native Slack, Discord or Telegram chat, a download link from artifact storage, or both. The 100-word summary limit applies only where the file is sent; where neither works for the current chat, such as Web Chat for an Agent without artifact storage, the full answer stays in chat. The block says it wins over Template wording on these points, so it also governs existing Agents and custom Templates from their next start. Role Scope keeps small work that serves the Agent's role in scope and declines unrelated requests in one sentence. See [`../architecture/runtime-and-deployment.md`](../architecture/runtime-and-deployment.md).
- The start-time model allowlist re-check applies only to Agents carrying an explicit override. An inheriting Agent runs Organization policy: its Organization's own default is held inside the allowlist by invariant, and a platform default it may instead be following is outside any Organization's control.
- Slack agents require bot and app tokens. Teams agents require app ID, app password, and tenant ID. Telegram and Discord agents require a bot token. Agent Barn Telegram agents use Agent Barn's own shared bot and need no token; an Agent holds either Telegram type, never both. Native Telegram answers group messages only when the bot is mentioned or replied to, except in Listen-in groups, and answers DMs without a mention. Runtime-owned Teams keeps its Azure messaging endpoint on Agent Barn: the authenticated relay applies the Connection's DM/channel policy and forwards accepted activities to the private runtime listener. Discord bots must enable Message Content Intent; bots using role-based access must also enable Server Members Intent so native admission can establish membership. Discord uses Hermes' native user, role, and channel gates: access is closed unless an allowlist matches or Allow all users is enabled. User allowlists apply in DMs and server messages; role and channel allowlists apply in server messages. It has no separate guild or DM policy switches.
- Agents apply their Connection policy in shared channels and groups. Slack exposes every-message and start-only thread mention policies; Telegram accepts a mention or reply to the bot in groups, with DMs exempt. Discord's Require @mention setting, on by default, decides whether server messages need a mention. Slack and Discord Listen-in channels and Telegram Listen-in groups let the Agent read unmentioned messages and post only when useful; an OpenClaw Agent can't have Require @mention off while it has listen-in rooms. Native admission configuration is generated at start, while Teams policy remains at the authenticated public relay; see [`../architecture/runtime-and-deployment.md`](../architecture/runtime-and-deployment.md).
- The generated Slack app manifest enables a writable Messages tab. The Connection's DM policy controls which incoming DMs the Agent accepts; it does not change Slack's App Home settings. Apps created from an older manifest with DMs disabled must enable Messages Tab and allow users to send messages under Slack app settings → App Home. It declares no slash command: Slack gives a command to only one app per workspace, so a person [links their Slack account](slack-links.md#linking-from-slack) by asking the Agent ([ADR](../adr/2026-12-09-slack-users-link-by-asking-the-agent.md)). Apps from an older manifest still declare `/agentbarn` with the `commands` scope; nothing answers it any more, so remove both from those apps.
- Each active Slack or Discord agent must use a distinct bot token within its platform (enforced globally); creating or updating with a duplicate returns 409. Deleting an agent releases its token for reuse.
- Platform is not changed through agent update. Runtime/platform compatibility is schema-validated.
- Agents are told how to attach a file to a reply (a `MEDIA:<absolute path>` line) only when a native Slack, Discord, or Telegram Connection carries their replies; the runtimes' native adapters upload the file. The path must be inside the runtime's workspace (`/workspace` on Hermes, `/home/node/.openclaw/workspace` on OpenClaw), where the agent can both write and attach it. Gateway-owned Connections deliver text only, so gateway-only Agents never receive that instruction. With artifact storage configured, the same Agents are told to attach the file and to publish a download link only when asked, when attaching fails, or in a workflow step ([agent-artifacts.md](agent-artifacts.md)).
- OpenClaw Agents keep each sender's direct messages in their own session (`session.dmScope: per-channel-peer`); OpenClaw's default would share one session across every sender's DMs. Direct messages therefore no longer run in the runtime's main session.
- Native OpenClaw Slack Connections accept inbound files up to 100 MB, so meeting recordings reach the Agent; larger files arrive as a placeholder naming the file and the limit.
- Per-Agent LiteLLM keys are encrypted at rest. Creation performs deterministic validation before allocating a key; if creation fails after allocation, the unowned key is deleted, and a failed deletion triggers a best-effort block as a safety fallback. Deleting an existing Agent soft-deletes it and blocks its key rather than deleting it, preserving the LiteLLM identity needed for historical spend attribution.
- Communication Connection settings and credentials are validated by the selected shipped Platform Plugin, encrypted independently of Agent Secrets, and omitted from read responses. An edit replaces only the credential fields it fills in; a blank field keeps its stored value. Configuration errors omit the raw inputs from Pydantic's validation output. Plugin validation messages can still identify invalid settings. Global plugin credential-identity constraints prevent two active Connections from owning the same bot/application identity where required.
- Communication health is independent of lifecycle: a provider session may be pending, connected, degraded, or errored while the Agent remains running. Retiring a Connection preserves its canonical Conversation Messages.
- The API rejects direct Agent configuration updates while an Agent is running, but running Agent read DTOs still expose the caller's configuration and secret permissions so the canonical UI can offer section-specific apply actions. Runtime configuration changes use `Apply & Restart`; Template selection uses `Apply` while stopped or `Apply & Restart` while running, with the latter stopping the Agent, selecting the published version, and starting it again. A running Agent's native Communication Connection changes also use stop, mutate, start because both runtimes read those settings only at boot. For stopped Agents, `Apply` changes the active pin and leaves the Agent stopped until the user starts it from the Agent detail page.
- Template-required skills are validated as explicit assignments during agent create, update, and repin, and cannot be removed while currently required.
- Each assigned skill is pinned to an exact version at apply time (mirroring template pins): `agent_skill.pinned_version`. Publishing a newer skill version never moves an existing pin, and an agent recovers from a bad version by re-pinning to an older one. Start mounts each assigned skill's pinned-version files; a version pinned by any agent is protected from skill version deletion.
- Provider requirements for assigned skills are validated during agent create/update against the agent's resulting Agent Secrets. Live validation of the credentials a create or update sets is part of the Agent Secret validation invariant in [`integrations.md`](integrations.md#invariants). Later edits to skill metadata are not revalidated at Agent start.
- Agents are soft-deleted; deletion also removes runtime resources, retires all owned Communication Connections (releasing their provider credential identities), and attempts to block the LiteLLM key.
- Secret values are encrypted at rest and omitted from read DTOs. Google Workspace credentials are validated as one service-scoped OAuth payload and materialized through the gog CLI; retired per-service Google providers are not supported.
- Agent Restore Points capture and restore only while the Agent is `STOPPED`, except scheduled snapshots, which capture a running Agent live. Only one capture or restore may be in flight per Agent — enforced by a database constraint, not only a service check — and a capture or restore stops a scheduled snapshot in progress to take its place. The per-Agent cap refuses a user's capture once their own captures that still hold a volume reach it. Backups taken before an update or a restore share that limit but are never refused: past it, the oldest of them is deleted, never the newest and never one a user took. Failed captures do not count, so a run of failures cannot lock an Agent out of capturing. Scheduled snapshots have their own limit, `RESTORE_POINT_SCHEDULED_MAX_PER_AGENT`, and the oldest is deleted past it.
- A restore point archive never contains credential material or state the runtime regenerates on boot, so it is not a byte-exact image of the volume. It also never contains a member a restore could not extract: capture offers every member to the same safety filter the restore applies, and drops what that filter refuses — a link pointing outside the volume, for instance, which is unusable once the volume is mounted somewhere else. The count of dropped members is reported with the archive's size. Without this a single such link fails the entire restore rather than costing one link. Reads authorize on `activity.read`; capture, restore, and delete on `agent.lifecycle.manage`. No restore-point-specific Permission exists.

Runtime startup retires the custom messaging bridge and audits old scheduled-job routing
without changing destinations or history. See [runtime assembly and sanitation](../architecture/runtime-and-deployment.md#runtime-neutral-communications)
before changing startup or restore behavior.

## Agent list metadata

Organization Agent reads expose `creator` (User ID, full name, and email),
`last_message_at`, and `last_activity_at`. Creator identity is immutable provenance, displayed as
“By <name>” on the team card, with email as the fallback when no name is set.
Legacy or deleted-user provenance is null and displays “Creator not recorded”;
the UI never guesses a creator from access assignments. The creation date is
labeled separately.

`last_message_at` is the greatest recorded Conversation Message occurrence time
across inbound and outbound directions and all Connections, including Web Chat
and retired Connections. It is independent of runtime health and billed calls.
`last_activity_at` is the later of `last_message_at` and the occurrence time of
the Agent's latest successful, non-memory billed model call (`cost_record`). It
exists because an Agent that only works on schedules, heartbeats, or Agent
Webhooks may write no messages while plainly working; message recency alone
reads it as dormant. Cost rows arrive through the sync job, so the call
side can lag the runtime by a sync interval. Failed calls and memory calls do
not count: a failing loop or post-conversation memory extraction is not the
Agent doing its job. Only a timestamp is exposed, never call content, spend, or
tokens.

Reads use the Agent visibility query and require `activity.read` for that
Agent for both fields; without it the timestamps are null and the card says
“Not available”. (The Activity cost endpoints additionally require `cost.read`
because they return spend; this single timestamp does not.) With permission, a
null `last_activity_at` means “No activity yet”. No message content is returned.
An older API response that omits the field also displays “Not available”.
The card labels it “Last active” and shows relative recency; the exact timestamp
in the reader's local time zone appears on hover or keyboard focus. A last
activity 14 or more days old, or none yet, is highlighted as quiet, and the
dashboard header counts quiet Agents on the loaded page from this field alone,
without further queries. Late ingestion uses occurrence time rather than
insertion time.

### Agent summaries

`GET /organizations/{organization_id}/agents/summaries` is the Agents list cut
to what list screens show: `AgentSummaryRead` carries identity, status, type,
parent, creation, suspension and quarantine time, `creator`, `last_activity_at`,
`configured_platform_keys`, the model fields and `allowed_actions`. It takes the
same filters and pagination as `GET .../agents` and uses the same visibility
query and `activity.read` rule, so every field says exactly what the full read
says about that Agent. It skips secrets, skills, size, template and update
state, which cost kilobytes per Agent and most of the list's queries. Team,
task, workflow, settings and switcher lists read summaries. A screen that needs
any other field reads the Agent itself, or the full list when it needs it for
many Agents (installing a Playbook reads each Agent's skills).

Team cards are whole-card links with keyboard navigation and no separate Open
button. A single “Hire a teammate” card follows the displayed teammates in the
dashboard grid and opens the hiring dialog with a click or keyboard activation.
It remains available when the team is empty or search has no matches. Teammate
cards truncate long names to one line (the full name shows on hover), and their last-active footers stay at the bottom. Cards do not show a pending model; the Agent detail page does (see [Agent settings](agent-settings.md)).

The Team page reads every page of the team's summaries (with Bots), so its
counts, search and filters cover the whole team, not a first page. Bots show
inside their Parent Agent, never as teammates of their own: a card fans up to two
Bot faces out behind the parent's avatar (one and a "+N" past two) and names them
under the model, and a list row opens with a chevron to a row per Bot, with its
own status, model, channels and last activity, each linking to the Bot. Opened
rows live in the URL (`bots`, the Parent Agent ids). Search and filters match a
Bot as well as its parent: a parent stays when either matches, and when a Bot
does, its list row is held open on just the matching Bots. The header's counts
are Parent Agents only. The team's health is one request per 100 Agents, Bots
included; a Bot's pod is its parent's, so the API probes it once. The team shows as cards (the default) or as a list, one row
per teammate with the card's status, model, runtime and channels, and last
activity in columns; the list has no hire card, since the header's Hire agent
button stays. The browser remembers the view (local storage). Filters on the
status a card shows (plus quiet for two weeks, as the header counts it), the
model and a connected channel apply in either view together with the search,
and live in the URL (`status`, `model`, `channel`).

List reads batch shared credential labels for the visible page within the
Organization; resolving each card must not issue a credential lookup per Agent.
Response fields and credential-content exclusion match detail reads.
Pin display queries load only IDs, keys, and versions, and credential list
projections load only labels and references, excluding Markdown and encrypted
payload columns. Home cards poll health every 30 seconds only for running
Agents with `activity.read`; without that permission, a running Agent is labeled
“Running” without claiming a known health state. Each card shows its state as a
presence dot on the avatar and a labeled badge (Working, Initializing,
Disconnected, Needs attention, Running). A stopped Agent shows a muted Idle status in
the card footer in place of the labeled last-active time, and is not counted as
quiet.

Integration readiness reconciliation preserves retryable image/configuration diagnostics; it does not treat them as runtime exits.

## State model

```text
create Agent ───────────────────────→ STOPPED
STOPPED or ERROR ───────── start ───→ RUNNING or ERROR
RUNNING ────────────────── stop ────→ STOPPED
RUNNING ──── unused for its window ─→ STOPPED   (idle autostop)
RUNNING ──── model taken away ──────→ ERROR
any non-deleted state ──── delete ──→ soft-deleted
```

A capture or restore of an Agent Restore Point also blocks start and delete while it runs, because the Agent's volume is ReadWriteOnce and the Job holds it. A scheduled snapshot blocks neither: it only reads the volume, beside the running Agent.

Starting an already running agent and stopping an agent that is not running are conflicts. Start renders the pinned template anew, creates a fresh ingest key, rebuilds runtime resources, and clears a previous error on success.

Any failure during provisioning — not only Kubernetes resource creation — moves the Agent to `ERROR` and records its normalized failure. The exception is a deterministic precondition, raised as `AgentProvisioningPrecondition`: an already-running Agent, a missing pinned template, a model the Organization no longer allows, and a Google Workspace credential the server cannot complete are answers to the request, so they keep their own status codes and leave the Agent's state untouched. Exempting a failure is a decision made at the raise site, not a property of its type; anything else raised while provisioning is recorded. A model whose LLM Provider Connection the Organization can no longer use is raised as `ModelUnavailable`, an `AgentProvisioningPrecondition`: a start of the Agent itself answers `400` with the provider message and keeps its state, while a Bot whose setup it fails at its Parent Agent's start is recorded as `MODEL_UNAVAILABLE`, "The agent couldn't run — its model was no longer available to this organization. Choose another model or ask a Platform Administrator, then start the agent again.", with no detail. A running Agent or Bot whose LLM provider or model a Platform Administrator takes away is stopped into `ERROR` with the same `MODEL_UNAVAILABLE` failure ([LLM providers](llm-providers.md#provider-access), [ADR](../adr/2026-12-03-platform-administrators-take-providers-away.md)). A successful start is the only thing that clears a recorded failure.

## Primary flows

### Create

Creation requires `agent.create`, resolves the requested Template Version or latest version, validates required Skills and tool-provider credentials, live-validates supported provider credentials from the exact request, and atomically persists the Agent with creator provenance and explicit Agent Owner access. It persists Agent Secrets, assigns Skills, and creates a per-Agent LiteLLM key when configured only after deterministic and live preflight validation. New Agents are headless and `STOPPED`; Communication Connections are added independently after creation. Agent General Access defaults to Restricted, so no other Member receives access automatically. `file_sync_enabled` (default true) chooses whether [File Sync](sync-provider/README.md#agent-file-sync) keeps an Agent Folder for the new Agent; an Agent created with it false gets no folder.

### Suggested names

The hiring dialog suggests `<first name> the <template name>`. It cycles initials A–Z using the
Organization's total persisted Agent count modulo 26, including soft-deleted Agents and manually
named Agents. Each suggestion randomly chooses a distinct spelling from the supplied names for
that initial. Existing Agents contribute to the count and retain their names. Deleting an Agent
does not rewind the sequence. No separate counter or name uniqueness constraint is maintained.

`GET /organizations/{organization_id}/agents/name-suggestion` requires `agent.create` and returns
only `first_name`; it does not reserve or persist a name. Concurrent dialogs may repeat names,
and creation preserves the submitted name even when another creation has changed the count.
The create API still requires `name`. Failed creation does not advance the count; failure to
start an already-created Agent does.

Before Template selection, and for the `General Purpose` display name, the suffix is `Assistant`.
Other Template display names are used verbatim, truncated only when needed to fit the 255-character
Agent name limit. Template changes update the suggestion until the user edits the name manually.
The dialog retains its first name throughout the opening, offers manual entry and retrieval retry
on failure, and has no shuffle control. Reopening fetches a fresh suggestion.

### Update

PATCH updates are stopped-only unless an integration update explicitly requests `restart: true`. Integrations settings use this server-owned [validation and restart flow](integrations.md#invariants), which validates before stopping a running Agent. The Agent Size also has a separate contract: it has its own route, which a running Agent accepts and applies at its next start. Update can change runtime-relevant configuration, repin to an existing template version, add/remove allowed skills, and upsert/remove Agent Secrets. For other configuration changes, the configuration UI owns the explicit stop/update/start sequence; integration credential changes use the server-owned apply flow linked above. Repinning requires both template_key and version and revalidates required skills. Template selection is the second write path onto the same pins and is likewise stopped-only: it names the pin's scope explicitly — platform, organization, or Agent-owned override — and may carry the skill pins and runtime settings that must hold with the selected version. A template's required skill pins are validated against the assignments the Agent will end up with rather than the ones it has, so a template and its own skills can move together; requirement checking follows the group contract, so an "at least one of" group is satisfied by one member at the required version and a second member assigned at another version is not a violation; credentials are checked only for the Skills a request adds or re-pins, because a Skill lineage records the requirements of its *newest* version and judging every assignment by those would block an unrelated template switch on a Skill version the Agent does not use; everything the selection carries is validated before anything is written and committed in one transaction, so a rejected selection leaves the pin, the skills, and the settings exactly as they were. A selection advances the Agent's revision even when it moves only skill pins, which is what makes the optimistic-concurrency check reject a stale timestamp and what serializes two concurrent selections. Resolving a shared pin by key and version alone cannot express the scope, because an Organization fork shares its platform lineage's key and restarts its own version numbering.

### Tuning and configuration overrides

The canonical Agent configuration page is a settings-style surface with Profile first, followed by Template selection, Communication Connections, Skills, Keys & Integrations, Agent-owned overrides, Restore points, and the Danger zone. Profile combines editable identity/runtime preferences with read-only runtime and deployment facts. Model is a choice between following the Organization's default and pinning a specific model; reads name the source and resolved value. The Skills section keeps its assignment editor visible for users with `agent.update`: selected Skills appear first in an “In use” card grid, and available Skills appear below in the Add skills grid. Selected cards carry an “In use” badge; the available catalogue has debounced API-backed search and progressive page loading. Every card opens the Agent-scoped detail view; in-use cards retain version pinning and Remove controls, while available cards expose a primary Add action. Removing a skill requires confirmation before it is staged. Add/Remove/repin changes enable `Apply` or `Apply & Restart` only when there is a valid pending change. Agent configuration changes use `Apply & Restart` for running Agents or `Apply` for stopped Agents. Communication Connections have independent schema-driven create/edit/enable/disable/retire workflows. Gateway-owned changes apply without restarting; native Connection changes restart a running Agent after confirmation. Connection mutation requires `agent.update`; credential creation, replacement, or retirement additionally requires `agent.secret.manage`. Secret values remain encrypted and are never returned.

The AF-253 Agent Template Override contract is a dedicated section of the canonical configuration page. It adds read-only history, one Agent-owned draft, explicit publish and version selection, immutable snapshots, source-labeled updates, rollback without draft mutation, optimistic concurrency, and Restart-only activation for running Agents. Published overrides also appear in the shared Template selection picker, where applying one uses the same `Apply & Restart` path. Platform Template publishing and Organization Template Updates never move existing Agent pins automatically.

### Start

Start renders the pinned Template, decrypts Agent Secrets, selects Hermes/OpenClaw builders, combines explicit Skills with provider-derived built-ins, materializes aai-cli integrations and Google Workspace's gog artifacts, appends Integration context and runtime behaviour policy, creates fresh Ingest and Communications protocol identities, and recreates Kubernetes resources. Gateway-owned Connection credentials stay in Communications; credentials for an enabled native Connection are materialized into the selected Agent runtime at start. Start also records the runtime image and manifest and the length of its AGENTS.md. A successful transition to `RUNNING` emits `agent.started`; its email handler notifies the Agent Creator and users with Agent Owner access, de-duplicated by email.

An Agent on a [Tier Hold](tiers.md#tier-holds) is refused before any of this, on every start path, the platform restart included: `409` `AGENT_SUSPENDED`, with the [Suspension](../../CONTEXT.md)'s `reason`. A suspension recorded while a start is under way stops the Agent once the start finishes.

### Failure emails

An Agent that ends in `ERROR` emits `agent.failed`, and its email says why and links to the Agent. One write saves the failure, decides whether to email and stages the Event (`AgentRepository.save_with_failure_event`), so neither a retry nor two failures at once can email twice.

- **At most one email per Agent per hour, until it is started again.** `failure_emailed_at` is when the last one was decided. A failure inside the hour still emits the Event, with `send_email` false, and is never emailed about later. A successful start clears it, so a failure or crash after one is emailed at once. A container Kubernetes restarts by itself is not a start.
- **Who.** The creator and explicit Agent Owners, each only if they can read the Agent when the email is sent ([access](rbac/IMPLEMENTATION-BRIEF.md#agent-access)). A Parent Agent's failure also goes to the creators and Owners of its Bots who can read their Bot, once per person, without a link.
- **Bots.** A failure of the shared pod is one Event, on the Parent Agent. A Bot that fails on its own has its own.
- **Updates and moves.** A failed start inside a managed update or a storage move emits nothing. The update emits once if it ends in `ERROR`, and the move once if it tried to start the Agent and that failed, in the write that ends the move. A Bot that failed on its own meanwhile shows its error but is not emailed about.
- **Stops.** A stop caused by a failure, as when the Agent's model is withdrawn, sends this email and not the "stopped" one.
- **Wording.** The reason is the category's fixed text. The Event carries only its code, so no cluster text reaches an email.

### Crash emails

The `agent-health-check` job (`api/domains/agents/health_check.py`, every minute) reads the pods of every running Agent and emits `agent.crashed`. It only notifies: the Agent's status never changes. The email has the same recipients as a failure email and shares its one per hour; a crash inside the hour is not emailed later.

| Seen | Crash |
|---|---|
| A container exit later than `exits_seen_until` | At once |
| A crash loop, or a container configuration error | At once |
| An image that can't be pulled | After 3 minutes not ready |
| Not ready for any other reason, a missing pod included | After 10 minutes |
| A Bot its ready pod does not list in `served_bots` | At once, for that Bot only |

- **Not a crash.** Exit code 75 is Hermes' own `/restart` command. An evicted pod counts only as not ready.
- **Once per episode.** `crashed_since` opens with the Event and closes once the Agent is ready with no crash exit in the last 10 minutes, or is started again. A Bot's closes once its pod serves it.
- **Updates, moves and restores** are skipped. The end of an update or a move sets `exits_seen_until`, so exits during it never count.
- **Web Chat.** The same job ends Web Chat messages an Agent that is down can't answer ([Web Chat](web-chat.md#when-the-agent-stops)).
- **Locking.** The job takes the lifecycle lock only when it has something to record, and reads the pod and the row again under it.

### Stop and delete

Stop snapshots logs before removing active runtime resources and marking the Agent stopped, clearing the recorded running model, runtime image, manifest and AGENTS.md length. A successful transition to `STOPPED` emits `agent.stopped`; its email handler notifies the Agent Creator and users with Agent Owner access, de-duplicated by email. Delete removes runtime resources, retires all owned Communication Connections (cancelling pending deliveries and releasing provider credential identities), soft-deletes the Agent, and preserves the record for history and cost attribution. A Parent Agent's delete also removes the ConfigMap and Secret of Bots deleted earlier, which otherwise stay until the Parent Agent stops. It also revokes memory credentials and grants and schedules [Agent Memory cleanup](agent-memory.md#deletion-cleanup). The same transaction deletes the Agent's [Tasks](agent-tasks.md#deletion) with their Notes and Files. When the Organization syncs files, the Sync Engine's next pass deletes the Agent's [folder at the provider](sync-provider/README.md#agent-folders), and the retire dialog says so. Individual Communication Connection retirement remains an independent Communications workflow. Workflows are not deleted with an Agent, and its workflow runs stay readable; see [Agent workflows](agent-workflows.md#ownership-and-authority). A start that finds its Agent deleted when it saves (the delete was committed while the start created the runtime) removes everything it created and answers `404` as for any deleted Agent. It removes the volume only after a second read confirms the Agent is deleted; when that read fails or finds the Agent live, the volume stays.

### Leftover report

The `agent-leftover-report` job (daily, 04:37 UTC) finds the Kubernetes objects of Agents that no longer exist and logs one summary line. It only reads the cluster, unless the cleanup below is on. It lists Deployments, Services and volumes named `agent-<id>` that carry the same `app` label, leaving out restore point objects, and reads a ConfigMap or Secret only by that name, for an Agent whose row is deleted or missing, an Agent deleted in the last 7 days, or any deleted Bot however long ago, since a Bot's ConfigMap and Secret are its only objects. An object the cluster is already removing (it has a deletion time) gets no verdict and is counted apart. Each Agent with objects gets one verdict:

- `live`: its row is live.
- `bot_of_running_parent`: a deleted Bot whose Parent Agent is running. Its ConfigMap and Secret stay until that Parent Agent stops.
- `too_new`: an object is younger than 30 minutes or of unknown age, so a start may still be under way, or the deletion is younger than 15 minutes, so a start running beside that delete may not have removed what it made yet. A later pass decides.
- `leftover`: its row is deleted, or it has no row but an `agent.deleted` event.
- `no_proof`: no row and no `agent.deleted` event. Nothing shows the Agent is gone, so these are reported apart and are never to be removed.

The line counts each verdict, each kind of leftover object and each kind of object being removed, and lists the ids of leftover Agents and of Agents without proof, 50 of each at most. A database or cluster error fails the pass; leftovers and objects without proof do not.

Each pass also keeps its result in `agent_leftover_report`, one row per namespace that the next pass replaces: when it ran, and every Agent it judged anything but `live`, with its verdict and the kinds of object found. The [environment health page](environment-health.md#what-the-page-shows) takes the ConfigMaps and Secrets it shows from there, and judges the Deployments, Services and volumes it lists itself by the same rules (`judge` in `leftover_report.py`).

**Cleanup.** With `AGENT_LEFTOVER_CLEANUP_ENABLED` on (the chart's `agentLeftoverReport.cleanupEnabled`, off by default), the pass then removes the objects of up to ten `leftover` Agents, the lowest ids first; the rest wait for the next day. Nothing of any other verdict is removed. For each Agent:

- It takes the Agent's lifecycle lock (a Bot's is its Parent Agent's). An Agent another start, stop or delete holds is left for the next day.
- It reads the row and the `agent.deleted` event again and judges once more. An Agent no longer `leftover`, such as a deleted Bot whose Parent Agent has started since, is kept.
- It deletes the Deployment, Service, volume, Secret and ConfigMap, in that order, as an Agent's own delete does, each only while it still has the uid the pass found. One already gone counts as removed.
- It records `platform.agent_leftovers.removed` with the kinds it deleted, even when a later delete of that Agent fails.

A volume's data is gone for good; an Agent is never undeleted, and its restore points are separate objects the report never counts. Any database or cluster error stops the cleanup and fails the run. Afterwards the pass is kept again without what was removed, so the health page stops showing it. See [the ADR](../adr/2026-12-30-leftover-cleanup-removes-proven-leftovers.md).

### Idle autostop

The `agent-autostop` job (daily, 03:02 UTC) stops a running Agent nobody has used for its Organization's idle window, so an unused Agent stops holding its pod and quota. Because it runs once a day, an Agent may run up to a day past its window before it is stopped. Its volume, Connections, schedules and everything else it has are kept; it is an ordinary stop.

- **Use** is the Agent's last activity, the **Last active** its card shows (`last_activity_at`): its latest Conversation Message in either direction on any Connection, Web Chat included, or its latest successful non-memory model call. An Agent with neither counts from when it was created. An Agent that works only on schedules, heartbeats or Agent Webhooks counts as used whenever it calls its model. A Parent Agent's Bots run in its pod and stop with it, so their use counts as the parent's. Model calls arrive through cost sync, so the call side can lag by a sync interval; the window is days, so that lag never decides.
- **Policy** has two levels, read at every sweep. The platform's is set by Platform Administrators in Platform settings → **Idle Agents** (`GET`/`PUT /platform/settings/idle-autostop`, `platform_idle_autostop_settings`): `enabled` and `max_idle_days` (1 to 90). Until one saves it, it is `AGENT_IDLE_AUTOSTOP_ENABLED` (default `true`) and `AGENT_IDLE_AUTOSTOP_DAYS` (default `7`). Each Organization's is in [Agent Settings](agent-settings.md#idle-autostop): `idle_autostop_enabled` and `idle_autostop_days`, each NULL to follow the platform.
  - **Platform on**: autostop is on for every Organization, and `max_idle_days` is the most it gets. An Organization may choose fewer days, not more, and cannot turn it off; a save that tries is refused with 400. An Organization without a window of its own uses `max_idle_days`. Lowering it does not rewrite Organizations' choices: a longer one is kept and held to the new maximum when read, so it applies again if the platform raises it.
  - **Platform off**: autostop is on only where an Organization turned it on, with any window from 1 to 90 days, `max_idle_days` where it chose none.
  - Platform changes are audited as `platform.idle_autostop.changed`. Nothing is stopped when a setting is saved; the next sweep applies it.
- **A start is not use**, whoever makes it: a person, a maintenance rebuild, a restart to apply a change, a model cutoff or a managed update. An Agent someone starts after it has been idle past its window is stopped by the next sweep unless it is used first. There was no grace period at rollout: the first sweep after the deploy stopped every running Agent already past its window.
- **What it skips**: Bots (their parent decides), held (suspended or quarantined) Agents, which `stop_running_held` already stops, and Agents with a managed update in flight.
- **The decision is made under the Agent's lifecycle lock**, on the row and activity read there, so a message or model call that lands after the sweep picked the Agent keeps it running. An Agent another lifecycle operation holds is left for the next sweep, and one suspended or quarantined since the sweep chose it is left to the held sweep, so its stop is not recorded as an idle one.
- The stop is `agent.stopped` by the `SYSTEM` actor `idle-autostop`, carrying `idle_days`. Its lifecycle email says so: the subject is "Agent <name> stopped after N days unused", the body says nobody had used it for that long, that everything it has is kept, and that it won't answer messages or run its schedules until someone starts it, with an **Open agent** link to its page. Nothing starts the Agent again by itself.

- **Ahead of the stop**, `GET /organizations/{organization_id}/agents/{agent_id}/idle-autostop` says when the sweep would stop the Agent if nobody uses it from now on: `enabled` and `idle_days` from the policy, and `last_used_at` and `stops_after` (last use plus the window), read the way the sweep reads them, Bots included. Both are null when it won't be stopped for being idle: autostop is off, the Agent is not running, is held, or is a Bot. It needs `activity.read` on the Agent, since it says when the Agent was last used. The Agent page's Overview shows the date as **Stops if unused**, and every section of the page warns once it is less than two days away, or past and waiting for the next daily check.

The Platform environment health page's [idle Agents](environment-health.md) is a separate, report-only rule (14 days, a person's message only) for cleanup candidates; it stops nothing.

### Managed update

`POST /organizations/{organization_id}/agents/{agent_id}/managed-update` is the one-click path behind the update banner shown when `update_available` is true. It requires `agent.lifecycle.manage` and also `agent.update`, because the rollback replays the recorded configuration and restore authorizes that as an Agent update; checking both up front keeps a refusal from surfacing later as an Agent left in `ERROR`. The Agent must be `RUNNING` with no restore-point operation in flight. The call returns `202` having only scheduled the work.

**While it runs.** The `202` marks the Agent as updating (`update_in_progress` on `AgentRead`), with one conditional write, so two requests cannot both start an update. Until the update ends, start, stop, delete, integration isolation apply, another managed update, the operator fleet rebuild, and restore point capture, restore, re-apply, and delete are all refused with `409`. The update's own capture and rollback restore are the only exceptions. The marker is a heartbeat the update refreshes on every poll. The update runs as a background task in one API process, so if that process dies the heartbeat goes stale after two minutes and the Agent is no longer blocked. The UI polls the Agent every 5 seconds while `update_in_progress` is true. Otherwise an open Agent is re-read every 10 seconds, the pace of its health, and when the window regains focus, so a start, stop or failure from another tab, another Member or the API shows without a reload. Its health is polled every 10 seconds on both the Agent page and its settings pages while it is running or failed, since the path bar's status reads that health and fetches none of its own. Detail/health reads defer crash teardown to the managed-update workflow while that marker is live. A ready pod succeeds only after its integration authentication handoff is complete; the update watcher promotes the verified integration generation without a second readiness probe.

**Steps.** The update stops the Agent and records the image its pod was actually running. It waits up to two minutes for the pod to let go of the volume; capture's own wait is only the 30s default grace period, and a person can retry that but an update cannot. Then it captures a Restore Point labelled "Automatic backup before managed update" with the `PRE_UPGRADE` origin and waits for it. Next it starts the Agent on the current platform images and polls the newest pod's readiness for `agent_update_ready_timeout_seconds` (default 600). The window starts when the start returns, so it has to cover pulling an image the node has never seen, init, the start script's installs, and the probe's 30s initial delay. The readiness probe sets no upper bound of its own: failures only mark the pod unready. Image pull errors do not end the wait, because the kubelet retries them and one registry blip must not roll an update back. A crash loop ends it once the container has restarted twice, and so does a container that cannot be created.

**Rollback.** If the new version is not ready in time, its start fails to provision, or any step after the backup raises, the update rolls back by itself. It stops the Agent if it is running, deletes the leftover Deployment, and waits for the volume. Then it restores the pre-update Restore Point with the recorded configuration replayed, and starts the Agent again on the image its pod ran before. The rollback's restore skips the Pre-Restore safety copy: the pre-update archive is newer than anything the failed update left on the volume. Without that copy, nothing runs before the restore Job wipes the volume. So a restore Job that dies with no output (OOM, deadline, eviction) counts as having touched the volume, and fails, rather than being read as "never started". When the rollback's restore fails, the pre-update Restore Point is made restorable again: a failed restore target keeps its volume, and the Job mounts that archive read-only. In that case, or when the restarted old version is not healthy either, the Agent is left in `ERROR` with its Deployment removed, so a manual restore is not refused for a pod still holding the volume. The restart is skipped after a failed restore, because a pod on a runtime the volume may no longer match is worse than none.

**Outcome.** `AgentRead.last_managed_update` records how the last update ended, and the next update clears it. A start also clears a `BACKUP_FAILED` outcome, since the Agent is then no longer as the failed backup left it. The outcomes are `SUCCEEDED`, `BACKUP_FAILED` (with the reason; the Agent was stopped but not changed, and its pin was not touched), `UPDATE_FAILED` (an update run without a backup did not come up healthy, so the Agent was stopped), `ROLLED_BACK`, and `ROLLBACK_FAILED`, each with the id of the backup when there is one. Only `ROLLBACK_FAILED` leaves the Agent in `ERROR`, so only it is also written to `last_error`, as `UPDATE_FAILED`; the Agent page shows a short note for each failure while the Agent is still in the state the update left it. Capture and restore are attributed to the user who asked for the update. The explicit Restart control stays a plain stop-and-start with no backup and no rollback.

**Without a backup.** When the backup fails, the update ends as `BACKUP_FAILED` and the UI offers "Update without backup snapshot". That sends `{"skip_backup": true}` to the same endpoint. The server accepts it only for a `STOPPED` Agent whose last outcome is `BACKUP_FAILED`, and answers `409` otherwise. Starting the Agent withdraws the offer: once it has run, the volume holds newer data with no backup, so a later stop does not bring the offer back, and the next update takes a backup as usual. The update then skips the stop and the capture and starts the new image. If the new image never becomes ready there is no archive to roll back to, so nothing is restarted: the Agent is stopped, its pin is put back, and the outcome is `UPDATE_FAILED`. The pin is the one the failed backup set, so the next start runs the image that worked for it. If the volume cannot be freed first, the Agent is left as it was and the outcome stays `BACKUP_FAILED`. A restore does the same through `skip_backup` on `POST .../restore`: no `PRE_RESTORE` backup is taken, and if its extraction then fails the target goes back to `READY` with the reason on the row, so it can be tried again. The choice is stored on the target row, not only on the Job, so this holds even when the Job is deleted before anyone reads it. A restore is not limited to after a failed backup: it already replaces the volume, so skipping the safety copy adds no new power. The update offer is a button in the note that says the backup failed, shown whenever the server would accept it, so it survives a reload. The restore offer is held only in the browser, so a reload goes back to the normal restore. Both choices are audited: `agent.managed_update.backup_skipped`, and `backup_skipped: true` on `agent.restore_point.restored`.

**Per-Agent runtime pin.** `pinned_runtime_image` is empty for almost every Agent, meaning "follow the platform-wide pin". Two things set it, both to the image the pod ran before the update, read from the pod itself because the platform pin can move underneath a long-running pod: a rollback, and a backup that fails before an update. Without the second, a plain start after a failed backup would run the new version with no backup, since the platform pin already names it. If neither the pod nor an existing pin says which image ran, a failed backup sets no pin rather than pinning the platform's image. A rolled-back Agent therefore stays on the runtime that worked for it across restarts and operator fleet rebuilds. Because the recorded image still differs from the platform target, it keeps reporting `update_available`, so the Update button stays offered. The next managed update clears the pin before starting the new image, and a successful update leaves the Agent following the platform again. An update without a backup that fails puts the pin back. A restore, manual or automatic, does not move the pin: the pin is desired state, and a later start uses it.

**Retention.** Automatic `PRE_UPGRADE` backups share `RESTORE_POINT_MAX_PER_AGENT` with the user's own captures. The limit never refuses one; once it is passed, the oldest automatic backup is deleted, but never the newest, and nothing is deleted while an update runs. Before the update starts its capture, it stops a scheduled snapshot in progress, so the update does not fail its backup over one.

### Capture and restore

An Agent Restore Point captures the Agent's persistent volume into an archive, run by a Kubernetes Job that mounts the volume. Depending on the deployment, the archive is stored either on a volume of its own or in the Agent's restore-point bucket in Garage, where each Agent has a storage limit; a capture that would pass that limit, or leave Garage too little free space, is refused before any Job starts. Restore points kept on volumes are moved into Garage in the background; while one is moving, restoring or deleting it is refused with `409` and a message to try again in a minute, and retention leaves it alone. Capture and restore each require a `STOPPED` Agent and wait for its pod to actually be gone: a stop waits for the pod to end before it marks the Agent stopped, but a managed update that fails deletes the Deployment and marks the Agent stopped without waiting, so its pod can still hold the volume. An Agent still shutting down is refused with a message saying to try again, because a Job that mounts the volume alongside a dying pod can archive or wipe files it is still writing. Capture and restore each require a `STOPPED` Agent: the volume is ReadWriteOnce, so the Job cannot hold it while the Agent pod does. An Agent that has never started has no volume yet and is refused with a distinct message from the legitimate case of an Agent whose volume holds only regenerated state, which captures zero files and is still ready.

The archive excludes credential material — for Hermes the plaintext provider-token store and its decryption key under `.config/aai-cli` — every file the runtime's start script rewrites on boot, the runtime-owned configuration and plugin state that cannot be rebuilt (OpenClaw's `openclaw.json` and `npm/`), the durable message spool, whose restoration would re-send or drop queued messages, and the [Tasks in flight](agent-tasks.md#when-the-agent-stops-mid-task), which belong to the runs of that moment. It retains each runtime's agent-owned `USER.md`, which lives in different places per runtime.

Restore first captures the current volume as a Pre-Restore Restore Point, then validates the chosen archive, wipes the target and extracts, all inside one Job so the safety net is on disk before anything is destroyed. A corrupt or unsafe archive is rejected before the wipe, leaving the volume untouched. The wipe is total: everything the archive did not capture is cleared, which is what removes a revoked credential from the Agent's tool store or a skill it no longer has. The installed plugin store is captured, so a restore rolls plugins back together with the record of them rather than leaving the two disagreeing. Restored files are given the ownership the volume already had, because OpenClaw's ownership repair on boot is not recursive. A restore is never retried automatically, because a second attempt would capture the already-wiped volume over the good backup. When a restore fails, the failed phase decides the outcome: if the safety net never finished, the Agent volume was never touched and the chosen restore point stays ready; if it did finish, the Pre-Restore Restore Point stays ready as the rollback path. When the phase cannot be established — which includes every restore killed by its time limit, since Kubernetes deletes the Job's pod and its logs with it — neither volume is released: the Pre-Restore Restore Point is marked failed but keeps its volume, so it can be inspected or deleted rather than lost.

Two consequences are worth stating plainly. The runtime's own session history lives on the volume and rolls back with it, while Agent Barn's conversation record does not — after a restore the product's history is ahead of the runtime's, which is correct because the product record is the audit trail. And deleting an Agent destroys its restore points irreversibly even though the Agent row itself is only soft-deleted, so deletion is the one path this feature cannot undo.

Each Restore Point also records the Agent's pins at capture time — template pin, model, command approval, verbose mode, turn limit, and skill version pins — in a versioned, display-oriented configuration manifest. The manifest never holds credentials. It records the template pin's scope (platform, organization, or Agent-owned override) rather than the display pin type, because an Organization fork shares its platform lineage's template key and restarts its own version numbering, so scope is what separates two pins that otherwise read alike. Manifest version 1 predates the template and skill pins; a Restore Point carrying one reports those fields as unrecorded, which is not the same as recorded-and-empty, and cannot be replayed. The turn limit arrived within version 2 as an optional key: a manifest without it reports the limit as unrecorded and leaves the Agent's limit alone on replay, while a recorded null replays as the platform default. Version 3 marks the point from which an OpenClaw Agent's command approval mode had an effect: an OpenClaw manifest below it replays, and is shown, as `off`, whichever mode it recorded. Versions 2 and 3 can both be replayed.

Scheduled snapshots are taken by their own job: a running Agent whose newest scheduled snapshot is older than `RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES` gets a new one, a few Agents at a time. The capture Job mounts the volume read-only next to the running pod, on the same node, so the snapshot holds files as they were while being read; see [`../adr/2026-10-27-scheduled-snapshots-capture-live.md`](../adr/2026-10-27-scheduled-snapshots-capture-live.md). Each Agent keeps its newest few and only its newest failed attempt. They are listed apart on the configuration page, with the time each was taken, so a user can restore the one from just before a change went wrong.

A restore point's status is resolved by reading it, and also on a schedule, so a capture nobody watches still reaches a terminal state and still gives its volume back. The scheduled pass also applies a configuration replay a restore still owes, and deletes restore point volumes and Jobs that no row owns — matching each back to its row through a label, or through the resource's own name when that label is absent, because the stored Job name is cleared once a row goes terminal. Because it deletes storage from a comparison rather than from an instruction, it leaves recently created resources alone, caps how much it removes per run, refuses to delete anything it cannot positively identify, and fails no rows when the listing it compares against is empty or failed.

Restore Points are surfaced on the canonical configuration page as their own section, gated on `activity.read` to read and `agent.lifecycle.manage` to capture, restore, or delete. The list reconciles on read, so the client polls while any entry is non-terminal or owes configuration replay, and stops once both are resolved; it pages, because system-created and failed entries occupy the list without counting against the per-Agent cap and each entry holds a volume until it is deleted. Capture and restore are offered as disabled controls carrying their reason — Agent running, an operation already in flight, or the cap reached — rather than as requests the API refuses.

Restoring may optionally replay the recorded configuration. The replay is opt-in, off by default, and both permissions are settled when the restore is requested: `agent.update` for the configuration alongside the lifecycle permission for the volume. The recorded configuration is checked before the Job starts, so one that can no longer be applied refuses the restore outright rather than costing the Agent its files first. The intent is then stored on the restore point and the configuration is written only after the Job confirms the volume is back — a restore that fails leaves the configuration untouched, and no browser has to stay open for the replay to happen. The intent is swept separately from the row's status, so work interrupted between the two survives; completion is committed atomically with the configuration and its audit events under the Agent's lifecycle lock, so two readers cannot both apply it and it cannot land beside a start or a delete; pending replay also blocks lifecycle operations until it is resolved; and it is attributed to the Member who asked for the restore, not to whoever captured the restore point. The selection is rebuilt on the server from the stored manifest, so what was checked before the Job is what is written after it, and it goes through the same validation and the same write as any other configuration change. If it cannot be applied by then, the volume restore still stands and the restore point records why the configuration did not follow.

### Manage access

Share-management endpoints expose locked Agent Access Roles and one canonical Agent share snapshot. `GET /agents/{agent_id}/share` returns Agent General Access plus explicit Agent Access assignments, and `PUT /agents/{agent_id}/share` replaces both in one transaction. Implicit Organization Owner/Admin authority is not a revocable assignment. Share changes take effect on the next request; missing, cross-Organization, or inaccessible resources retain the documented 404 concealment behavior. Custom Agent Access Roles are added by AF-216, and access-management UI is added by AF-217.

## Source map

| Concern                                     | Authoritative source                                                                                                                                                                                         |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Persistence, enums, request/read contracts  | `../../api/domains/agents/models.py`                                                                                                                                                                         |
| Runtime versions                            | `../../api/domains/agents/runtime_versions.py`                                                                                                  |
| Lifecycle and cross-domain orchestration    | `../../api/domains/agents/service.py`                                                                                                                                                                        |
| Tenant/access-scoped persistence            | `../../api/domains/agents/repository.py`                                                                                                                                                                     |
| Agent visibility and effective actions      | `../../api/domains/agents/authorization.py`                                                                                                                                                                  |
| Agent Access workflows                      | `../../api/domains/agents/access_service.py`                                                                                                                                                                 |
| Restore point capture, restore, and reconciliation | `../../api/domains/restore_points/`                                                                                                                                   |
| Restore point Job entrypoint and exclusion sets | `../../api/domains/agents/restore_point_job.py`                                                                                                                          |
| HTTP routes                                 | `../../api/domains/agents/routes.py`                                                                                                                                                                         |
| Communication Connections and Plugins       | `../../api/domains/communications/`                                                                                                                                                                          |
| Agent Webhooks and Webhook Invocations      | `../../api/domains/agent_webhooks/`, [`agent-webhooks.md`](agent-webhooks.md)                                                                                                                                |
| Runtime resources                           | `../../api/domains/agents/builders/`                                                                                                                                                                         |
| Integration and skill artifacts             | `../../api/domains/agents/aai_cli_artifacts.py`, `../../api/domains/agents/aai_cli_skills/bundled/skills/`, `../../api/domains/agents/gog_artifacts.py`                                                      |
| UI contracts and hooks                      | `../../web/src/features/agents/schemas.ts`, `../../web/src/features/agents/hooks/`                                                                                                                             |
| UI components                               | `../../web/src/features/agents/components/`                                                                                                                                                                   |
| Model inheritance and Organization defaults | `../../api/domains/agent_settings/`, [`agent-settings.md`](agent-settings.md)                                                                                                                                |
| Idle autostop sweep and decision            | `../../api/domains/agents/idle_autostop.py`, `../../api/tests/integration/test_agent_idle_autostop.py`                                                                                                       |
| Idle autostop policy, platform ceiling      | `../../api/domains/agent_settings/lookup.py` (`resolve_idle_autostop`), `../../api/domains/agent_settings/platform_service.py`, `../../api/tests/integration/test_platform_idle_autostop.py`               |
| Integration coverage                        | `../../api/tests/integration/test_agents.py`, `../../api/tests/integration/test_agent_rbac.py`, `../../api/tests/integration/test_agent_general_access.py`, `../../api/tests/integration/test_agent_logs.py` |

## Related decisions

- [`2026-07-21-separate-organization-and-agent-access-roles.md`](../adr/2026-07-21-separate-organization-and-agent-access-roles.md)
- [`2026-07-21-additive-agent-general-access.md`](../adr/2026-07-21-additive-agent-general-access.md)
- [`2026-08-09-agent-scoped-template-overrides.md`](../adr/2026-08-09-agent-scoped-template-overrides.md)
- [`2026-08-19-organization-scoped-agent-settings.md`](../adr/2026-08-19-organization-scoped-agent-settings.md)
- [Gateway ownership (partially superseded)](../adr/2026-08-22-agent-barn-owned-communications-gateway.md)
- [Native runtime gateways](../adr/2026-09-16-native-runtime-gateways-for-chat-platforms.md)
- [`2026-09-10-restore-points-use-tar-jobs-not-csi-snapshots.md`](../adr/2026-09-10-restore-points-use-tar-jobs-not-csi-snapshots.md)

## Change impact

Lifecycle, visibility, Agent Access Role, explicit Agent Access assignment, or Agent General Access changes affect Agent API contracts, authorization predicates, Membership deletion behavior, UI schemas and controls, and Agent integration tests. Runtime changes additionally affect both runtime builders, Kubernetes cleanup, logs/health, and the runtime-neutral Communications protocol. Template/Skill changes require checking creation, repinning, update validation, and integration tests. Platform changes belong to the Communications domain and must not introduce Agent lifecycle or runtime-builder branches.

## Runtime diagnostics

`GET /agents/{agent_id}/diagnostics` requires `activity.read` on a visible Agent.
It returns a read-only observation of the newest non-deleting pod for a RUNNING
Agent, including failed pods: creation time, readiness, restart count, allowlisted
waiting/termination reason, exit code, and latest termination time. Kubernetes
exception bodies and container status messages are never returned. Current and
previous `agent` container logs use the existing Agent log authorization boundary,
with timestamps, a 100-line/32 KB limit per instance, and explicit availability.
Log access failure (400/403/404) preserves the pod evidence. Other upstream failures
return a safe 503. STOPPED/ERROR Agents and missing pods have no current evidence;
stored provisioning errors and retained Logs remain separate sources.

This is not durable crash history. Pod replacement resets counts and can remove
previous logs; the latest exit does not establish when a crash loop began. Reading
diagnostics never restarts an Agent, executes a command, or mutates its workspace.

How much CPU and memory the container is using, against its limits, is a separate
read behind the same `activity.read`: the Resource usage tab. See
[`resource-usage.md`](resource-usage.md). Its out-of-memory callout reads
`termination_reason` from these diagnostics.

When artifact storage is configured, Agent creation queues a durable storage
request in its creation transaction and returns without waiting for Garage.
Storage failures leave the Agent available for text. Existing Agents can request
storage from Files; progress and retry follow the
[artifact lifecycle](agent-artifacts.md#per-agent-storage-authority).
Deliberately disabled storage creates no provisioning request.
