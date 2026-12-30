# Agent Barn

Agent Barn manages organization-owned AI agents that use a selected runtime and versioned configuration, and communicate through zero or more connections supplied by shipped Platform Plugins.

## Language

**Organization**:
The tenant boundary that owns agents, templates, skills, memberships, and organization-scoped activity.
_Avoid_: workspace, tenant account

**Installation**:
One running Agent Barn deployment, identified by the single generated id in its database, such as the hosted cloud or a customer's self-hosted cluster. Product analytics reports it as a group. See [`product-analytics.md`](docs/features/product-analytics.md).
_Avoid_: instance, tenant, environment

**Organization Creator**:
The user who originally created an Organization, retained as immutable provenance. Creation grants an Organization Owner Membership, but later ownership changes do not change the Organization Creator.
_Avoid_: Organization Owner, current owner

**Organization Status**:
The platform-controlled lifecycle state of an Organization: Active or Suspended. Suspension preserves the Organization and its Memberships while disabling organization-scoped access and runtime activity until reactivation.
_Avoid_: deleted Organization, disabled Membership

**Organization Creation Limit**:
The deployment-configured maximum number of non-deleted Organizations attributed to one Organization Creator. Active and Suspended Organizations both count, and Platform Privilege does not bypass the limit.
_Avoid_: Membership limit, ownership limit, Platform Administrator quota

**Model Spend Limit**:
The amount an Organization or one of its Agents may spend on model calls in one renewal period. An Organization's limit in force is its own limit when it has set one, otherwise its Spend Ceiling; an Agent's is its own limit when it has one, otherwise the Organization's default Agent limit, and never more than the Organization's. Zero is a real limit of nothing. The Organization and all its Agents share one renewal period and renew together. Enforced by the proxy at request time, so it binds late rather than exactly — a spend cutoff, not an invoice ceiling.
_Avoid_: budget, allowance, quota, cap

**Spend Ceiling**:
The most an Organization may spend on model calls in one renewal period, set by a Platform Administrator. Every Organization has one, starting at the deployment default. The Organization may set a lower Model Spend Limit of its own, never a higher one, and lowering the ceiling beneath that limit pulls it down.
_Avoid_: allowance, plan limit, platform budget

**Trial Organization**:
The one Organization a self-signed-up user gets, on the Free Tier; an email address gets one trial, ever, and the platform may cap how many trials are active at once. It runs up to Free's Agent limit, and its Model Spend Limit is its Trial Credit, Free's one-time credit, granted once rather than every renewal period. The user who signed up creates no other Organizations until the trial is ended, even after deleting it. A trial whose credit runs out is expired: it keeps its Agents but no longer counts as active. A Platform Administrator ends the trial, choosing the spend limit it goes on to, or subscribing to a paid Tier converts it; either way it is then an ordinary Organization.
_Avoid_: free plan, trial account, demo org

**Trial Credit**:
The one-off Model Spend Limit a new Trial Organization starts with: the Free Tier's one-time credit, set by Platform Administrators for trials created afterwards. When it is spent the trial's Agent stops; it never renews.
_Avoid_: free credits, balance, allowance

**Agent Limit**:
How many live Parent Agents an Organization may run (a Bot runs in its Parent Agent's pod and takes no place): its own, when a Platform Administrator has set one, otherwise its Tier's, otherwise the trial setting for a Trial Organization or the deployment's default for any other. Lowering it never removes Agents; it only refuses new hires.
_Avoid_: seat count, agent quota, plan size

**Bot Limit**:
How many live Bots each of an Organization's Parent Agents may hold: its own, when a Platform Administrator has set one, otherwise its Tier's, otherwise the platform's default (5 until one is saved). No more than 10, as a Bot's slot names its ports. Lowering it never removes Bots; it only refuses new ones.
_Avoid_: bot quota, bots per agent setting

**Tier**:
A named package from the platform's catalog: what an Organization pays, the usage it is granted, its Agent Limit, the Platforms its Agents may be reached on, and the features it may use. Free is granted at sign-up, a paid Tier is kept by a monthly subscription, a contact-only Tier is assigned only by a Platform Administrator, and the system's none Tier allows nothing. An Organization without a Tier is platform-managed and may use everything; for now only a Platform Administrator puts an Organization on one. See [Tiers](docs/features/tiers.md).
_Avoid_: plan, subscription level, package

**Subscription**:
What keeps an Organization on a paid Tier, one period at a time. Its provider takes the payment: Stripe where the platform takes payments, otherwise a demo provider that charges nothing. Each paid period grants the Tier's Monthly Usage Allowance; a failed payment leaves it past due through the payment grace period; when a subscription ends, the Organization drops to Free and keeps its credit.
_Avoid_: plan, membership, recurring purchase

**Monthly Usage Allowance**:
The credit a paid Tier grants each subscription period. Spend is counted against it first, and what is left of it expires when the period ends; purchased, trial and one-time credit never expire.
_Avoid_: monthly credit, quota, included usage

**Tier Hold**:
A Suspension whose reason is `tier`: an Agent, Connection, Agent Webhook or Agent Memory stopped or switched off because the Organization's Tier no longer covers it. Owners and Admins choose which Agents stay held, and switch the rest back on once the Tier covers them again.
_Avoid_: frozen, disabled by plan

**Suspension**:
The state of an Agent, Connection, Agent Webhook or Agent Memory that was stopped or switched off without being deleted, recorded with when and why (`suspended_at`, `suspension_reason`). Each owns its own; a suspended Agent can't start and takes no place in the Agent Limit. A Tier Hold is the only reason so far.
_Avoid_: paused, blocked

**Tier Entitlement**:
One feature or Platform an Organization's Tier lets it use. It is checked after authorization and is not a Permission: it refuses only new or more use, so what an Organization already has can still be read, edited, disabled and deleted. Anomaly detection is the exception: it stops while the Tier does not allow it and resumes when it does.
_Avoid_: tier permission, feature flag

**Credit**:
How an Organization on a one-off Model Spend Limit pays for model spend: in advance, never renewed. Its ceiling is the sum of its Credit Grants, and its Agents spend from it down to zero; no Organization or Agent limit sits beneath it. Trial Organizations start on Credit.
_Avoid_: prepaid budget, wallet, tokens

**Credit Grant**:
One recorded change to an Organization's Credit: its Trial Credit, a purchase, a refund or chargeback (negative), or a Platform Administrator's adjustment.
_Avoid_: top-up record, transaction, payment

**Credit Balance**:
An Organization's Credit less everything it has spent. It can fall below zero, for example after a chargeback of credit already spent, and the next Credit Grant pays that off first.
_Avoid_: remaining budget, wallet balance

**Trial Onboarding**:
The steps a self-signed-up user goes through after their first sign-in: their Agent is set up and started, they link Telegram to it, and they finish. Returning users who finished go straight to the dashboard.
_Avoid_: signup wizard, setup flow

**Spend Limit Coverage**:
Whether an Organization's Agents are actually bound by its Model Spend Limit. An Agent issued a key before the Organization had one is not covered until it is enrolled, so a limit set over uncovered Agents would silently miss them.
_Avoid_: enrolment status, team membership

**Platform Administrator**:
A user with platform-level authority to administer Agent Barn outside any single Organization. A Platform Administrator may also have normal Memberships, but platform authority is separate from Organization Membership authority.
_Avoid_: superuser, super admin, global role

**Platform Privilege**:
The platform-level grant that makes a user a Platform Administrator.
_Avoid_: global Membership, Organization Role, default Organization ownership

**Platform Viewer**:
A user granted read access to the Platform Usage page and nothing else on the platform: no settings, limits, Tiers, users or privileges. A Platform Administrator grants it; it creates no Membership. See [Platform Usage](docs/features/platform-usage.md).
_Avoid_: read-only admin, sales role, Platform Privilege

**Platform Resource**:
A global resource owned by Agent Barn itself rather than by an Organization.
_Avoid_: default Organization resource, shared tenant data

**Platform View**:
The product mode where a Platform Administrator manages Platform Resources and Platform Oversight Data without an Active Organization or direct access to Organization-owned resources.
_Avoid_: default Organization, admin Organization, global workspace

**Platform Oversight Data**:
An explicitly allowlisted, read-only representation of user, Organization, Membership, Agent, activity, model-usage, container resource-usage, namespace health, platform-borne cost, and Credit facts (Credit Grants and what was paid for them) used for cross-Organization governance. It excludes tenant content, configuration payloads, credentials, Secrets, and raw telemetry.
_Avoid_: Organization View, impersonation, unrestricted tenant access

**Organization View**:
The product mode where a user, including a Platform Administrator with Memberships, operates through Membership authority inside an Active Organization.
_Avoid_: tenant view, platform view

**Active Organization**:
The single Organization currently selected for organization-scoped product behavior. Platform View has no Active Organization.
_Avoid_: default Organization, primary Organization

**Membership**:
The relationship between a user and an organization, carrying exactly one organization role.
_Avoid_: organization user, user organization

**Personal API Key**:
A revocable, User-owned Bearer credential that accesses the product API using the User's current Organization Memberships and Agent Permissions. It may be read-only or full access.
_Avoid_: Agent Secret, runtime ingest token, Organization-owned key

**Agent Barn MCP Endpoint**:
The per-Organization MCP endpoint through which external AI apps work with that Organization's Agents, acting with the caller's own credential and permissions. It is inbound; an Organization MCP Server is a remote server Agents call outbound.
_Avoid_: Organization MCP Endpoint, connector, MCP server (for this endpoint)

**Connected App**:
A person's OAuth grant letting one AI app act for them in one Organization through the Agent Barn MCP Endpoint, with read-only or full access. The person can revoke it.
_Avoid_: OAuth app, integration, connector, authorized app

**Organization Role**:
A Membership's fixed organization-scoped authority. The roles are Organization Owner, Organization Admin, and Organization Member; an Organization can have at most one Organization Owner.
_Avoid_: Agent Access Role, user role, global role, superuser

**Permission**:
A named capability granted through an Organization Role or Agent Access Role and evaluated for the active Organization and, when applicable, one Agent.
_Avoid_: role check, global permission

**Agent Access Role**:
A permission-backed role governing what one Membership may do with one Agent. The locked defaults are Agent Viewer, Agent Editor, and Agent Owner; Organizations may define custom Agent Access Roles.
_Avoid_: Organization Role, Agent ownership, access level

**Agent Access**:
The relationship assigning one Agent Access Role to one Membership for one Agent. Organization Owner/Admin authority over all Agents is implicit and is not an Agent Access relationship.
_Avoid_: Agent ownership, Organization Membership

**Agent General Access**:
An Agent-scoped setting granting one Agent Access Role to all current and future accepted Organization Members, additive with explicit Agent Access. It is either Restricted or All Organization Members; new and migrated Agents are Restricted. Pending and removed Memberships receive nothing from it, and it never reduces Permissions granted by explicit Agent Access.
_Avoid_: General access, public Agent, shared Agent

**Agent Creator**:
The user who originally created an Agent, retained as immutable provenance. Creation grants explicit Agent Owner access, but creator identity is not itself an authorization source.
_Avoid_: Organization Owner, permanent Agent authority

**Agent**:
An organization-owned AI worker configured from one active shared Template Version or Agent Template Override Version, executed by one Runtime, and reachable through zero or more Communication Connections or Agent Webhooks.
_Avoid_: bot (except a Bot), pod

**Bot**:
An Agent created inside a Parent Agent. It has its own Template, Skills, Agent Secrets, Communication Connections, Configured Model, Agent Memory and Agent Access, and runs in its Parent Agent's pod as a Hermes profile or an OpenClaw agent. Bots share their Parent Agent's trust boundary, so a Bot is not a security boundary. Not yet available; see [Agent Bots](docs/features/agent-bots.md).
_Avoid_: persona, profile, sub-agent, child Agent

**Parent Agent**:
An Agent that holds Bots. Its pod serves itself and every Bot, and its lifecycle, Agent Size, Restore Points and logs cover them all.
_Avoid_: host Agent, main Agent

**Idle Autostop**:
Stopping a running Agent that nobody has used, by Conversation Message or model call, for its Organization's idle window, which the platform's caps while it has autostop on. An ordinary stop: everything the Agent has is kept, and it runs again only when someone starts it. See [Agents](docs/features/agents.md#idle-autostop).
_Avoid_: hibernate, sleep, scale to zero

**Configured Model**:
The model currently selected for an Agent. It describes present configuration, not necessarily every model the Agent used historically.
_Avoid_: model usage, observed model

**Observed Model Usage**:
The models and token usage attributed to Agent executions during a defined reporting period. It may include multiple models and may differ from the Agent's current Configured Model.
_Avoid_: configured model, current model

**LLM Provider Connection**:
A model provider account Agent Barn reaches models through, with the key it uses, kept by Platform Administrators for every Organization. Agents never hold its key; they reach it through the model proxy with their own keys.
_Avoid_: provider key, LLM credential, model provider setting

**LLM Provider Model**:
A model kept for an LLM Provider Connection, with the per-token prices recorded for it. A connection holds each model once.
_Avoid_: model route, deployment, model price

**Provider Access**:
The Organizations an LLM Provider Connection is open to: all, none, all except the listed ones, or only the listed ones. "All" and "all except" also cover Organizations created later.
_Avoid_: provider permission, provider allowlist

**Platform Features**:
Whether decisions, Agent Memory and Playbook extraction may use an LLM Provider Connection for every Organization, on or off for each connection. It is separate from Provider Access, which says whose Agents may use the connection's models.
_Avoid_: platform access, platform use

**Agent Resource Usage**:
The CPU and memory an Agent's container is using, against the limits it runs with. Each Agent reports its own; Prometheus stores it. It describes the container, not model calls or spend. Platform Administrators see it across every Organization, named from the database.
_Avoid_: model usage, observed model usage, cost, spend

**Capacity Limit**:
A ceiling on the total memory or CPU limits of the namespace's containers, typed in by a Platform Administrator, normally the namespace's ResourceQuota. It is entered by hand because the tenant service account cannot read the quota. Platform Resource Usage compares it with what the namespace's pods have committed in limits, which is not the same as what they use.
_Avoid_: quota (the cluster's own object), usage limit, budget

**Runtime**:
The implementation that executes an agent. Agent Barn currently supports Hermes and OpenClaw.
_Avoid_: platform

**Runtime Manifest**:
The set of platform change IDs included when a Runtime starts. OpenClaw and Hermes have independent manifests. A shared change belongs to both.

**Agent Restore Point**:
A captured, restorable copy of one Agent's persistent volume contents, together with a record of the Agent's configuration pins at capture time. Capture and restore both require a stopped Agent, and restore replaces the volume contents in place. The archive deliberately excludes credential material and any state the Agent's start script regenerates, so it holds the Agent's own work rather than a byte-exact image of the volume.
_Avoid_: snapshot, backup, volume image, checkpoint

**Agent Memory**:
Opt-in long-term memory that lets an Agent recall and retain through Agent Barn's Hindsight gateway, in addition to its Runtime's own memory. Its data contract keeps memories while memory is off and removes access when the Agent is deleted; they live outside the Agent's volume. The opt-in, Memory Grants, gateway, credentials, automatic Runtime use, and read-only viewing of an Agent's own and currently permitted Organization memories, an Owner/Admin Organization viewer, and asynchronous deletion purging are implemented. See [Agent Memory](docs/features/agent-memory.md).
_Avoid_: MEMORY.md, Runtime memory, knowledge base

**Built-in memory**:
The memory a Runtime keeps itself on the Agent's disk (Hermes `MEMORY.md` and `USER.md`, OpenClaw's memory notes). It is always on, cannot be switched off from Agent Barn, and is not shown by the memory viewer. Agent Memory adds to it and never replaces it.
_Avoid_: Agent Memory, Runtime memory, long-term memory

**Organization Memory**:
Agent Memory marked for sharing across one Organization. One Organization Memory grant gives an Agent either Read only access for recall or Read and write access for recall and explicit shared saves.
_Avoid_: team memory, shared bank

**Memory Grant**:
A directional permission, managed by Organization Owners and Admins, letting one Agent recall Organization Memory or one other Agent's private memories. Organization Memory grants allow either read only or read and write; another Agent's memory is always read-only. Granting or revoking access never rewrites stored memories.
_Avoid_: memory sharing, Agent Access

**Pre-Restore Restore Point**:
An Agent Restore Point the system captures automatically at the start of a restore, before the target volume is modified. It is the rollback path when a restore is unwanted or fails partway, and it does not count against the per-Agent retention cap.
_Avoid_: automatic backup, undo point

**Task**:
A piece of work an Agent records for itself, with a title, an optional description, a status of open, in progress, done or failed, and a timeline of Task Notes. A Task belongs to one Agent in one Organization, is visible to whoever may read that Agent's Tasks, and is deleted with the Agent. It is the Agent's own record, not what someone asked of it: that is a Request.
_Avoid_: job, ticket, issue, Request

**Task Note**:
An append-only entry on a Task's timeline. Notes are never edited or removed on their own; they go with their Task.
_Avoid_: comment, log line

**Task File**:
An Agent Artifact the Agent attaches to a Task. The Task keeps the Artifact for as long as the Task exists.
_Avoid_: attachment, upload

**Platform**:
The chat system through which an Agent interacts with people. Agent Barn support for a Platform is supplied by a shipped Platform Plugin.
_Avoid_: runtime

**Communication Connection**:
An Agent-owned configured relationship to one bot, application, account, or endpoint on a Platform. An Agent may have one active Communication Connection per Platform; retired Connections preserve history and may be replaced.
_Avoid_: channel, integration, platform config

**Chat Grant**:
Short-lived authority for an Agent to act for the Member whose chat message it is answering, issued only for a Member's recent message and rechecked against their current Membership on every use.
_Avoid_: delegated token, user impersonation

**Chat Origin**:
The conversation a piece of work was started from in chat (Connection, location and thread), kept so the Agent can report back there.

**Workflow Proposal**:
A workflow to create or a run to start that an Agent asked for in chat on a Member's behalf, posted by Agent Barn into that conversation and done only once that Member confirms it themselves; it lapses unconfirmed after 30 minutes.
_Avoid_: pending run, draft run, chat confirmation

**Agent Barn Telegram**:
The Platform through which Agents use one Telegram bot owned by Agent Barn and shared by every Organization, instead of a bot the Organization brings to the `telegram` Platform. Its Connections hold no credentials. People reach an Agent on it only after Telegram Account Linking, and only in private chats.
_Avoid_: shared Telegram, Agent Barn bot Connection

**Slack Link**:
Which Member of an Organization a Slack user is, in one Slack workspace, so the Organization's Agents in that workspace can act for them. Made automatically when the Slack email is the Member's verified email, or by asking an Agent in Slack to link their account and opening, signed in, the one-time link Agent Barn sends to that Slack user.
_Avoid_: Slack account linking, Slack identity

**Telegram Account Linking**:
Tying one person's Telegram account to one Agent's Agent Barn Telegram Connection, by opening a single-use link that a Member with `agent.update` issued and pressing Start. The link acts on that Member's authority and ends when they lose it. A Telegram account is linked to at most one Agent at a time; linking another ends the previous link, and that Agent keeps its own messages and files in the chat.
_Avoid_: pairing, Telegram login

**Agent Webhook**:
An Agent-owned HTTP endpoint through which an authenticated external system submits discrete work to that Agent. It is not a Platform or Communication Connection.
_Avoid_: webhook Connection, webhook Platform

**Webhook Invocation**:
A durable request accepted through one Agent Webhook, identified idempotently by the external system's optional event identifier when one is supplied. It records submission to an Agent Trigger Job, not the job's execution, output, or native delivery lifecycle.
_Avoid_: webhook message, Communication Delivery

**Agent Trigger Job**:
A one-shot job accepted and owned by an Agent Runtime after a Webhook Invocation. Its result is delivered through the Agent Webhook's selected runtime-owned Communication Connection when one is selected; with "No channel post" nothing is posted to chat.
_Avoid_: Communication Delivery, webhook reply

**Runtime-owned Connection**:
A Communication Connection whose provider transport, session, and delivery behavior run inside the Agent Runtime rather than the Communications Gateway. Agent Barn still owns the Connection record, credentials, policy, and operational visibility.
_Avoid_: native Connection

**Listen-in channel**:
A shared room, listed on a Communication Connection, where the Agent reads every message without being mentioned and posts only when it has something useful to add. Mentions are still required in every other room.
_Avoid_: ambient room, free-response channel, lurking

**Listen-in tools**:
The tools an Agent may use on a turn started by a message in a Listen-in channel that doesn't mention it. Every tool by default; an Organization Owner or Admin can limit an Agent to a list. Posting always works.
_Avoid_: listening tools, room tools

**Runtime Webhook Relay**:
The product API boundary that authenticates and policy-checks a provider webhook, then forwards the accepted request to a private Agent Runtime listener and returns that listener's HTTP response to the provider.
_Avoid_: native webhook, native service

**Connection Journal**:
The append-only, content-free operational history for one Communication Connection. Its entries are either Delivery Transitions, which belong to one durable Communication Delivery, or Connection Events, which record provider connectivity and recovery without a Delivery.
_Avoid_: message log, provider payload, diagnostics snapshot

**Delivery Transition**:
A Connection Journal entry describing one stage, error, or recovery attempt in a durable Communication Delivery's lifecycle.
_Avoid_: Connection Event, Event Delivery

**Connection Event**:
A Connection Journal entry describing a provider connection, degradation, error, or reconnect request that does not belong to a Communication Delivery.
_Avoid_: Delivery Transition, message failure

**Platform Plugin**:
A trusted, release-shipped module that supplies Agent Barn's support for one Platform.
_Avoid_: integration, runtime plugin, dynamically installed plugin

**Agent Email Address**:
The email address Agent Barn allocates to one Communication Connection on a Platform that is reached by mailbox rather than by a per-Connection endpoint. It is claimed when the Connection is created and released when the Connection is retired or its Agent is deleted; a released address stops routing, but its local part is never reissued, so a former correspondent can never reach a different Agent.
_Avoid_: mailbox, alias, inbox

**Agent Size**:
A named amount of CPU and memory, as a request and a limit, from the platform-wide catalog Platform Administrators keep. Every Agent runs on one: the size its Organization chose for it, or the catalog's default. A Platform Administrator decides which sizes each Organization may choose, and its Owners and Admins choose among them; a Platform Administrator may also set one Agent's size, which its Organization then cannot change. Values are chosen from the catalog, never typed in per Agent.
_Avoid_: preset (a Template word), plan, tier, instance type

**Agent Browser**:
An Agent's Browser setting: when its Organization's Owners or Admins turn it on, an Agent on a size with at least 2Gi of memory gets a headless Chrome at its next start. An OpenClaw Agent, which also needs a storage size of at least 2Gi, installs it onto its volume and is told how to use it; a Hermes Agent gets browser tools on the Chrome its image carries. It controls what a start gives the Agent, not whether the Agent may run a browser.
_Avoid_: browser permission, Chromium

**Template**:
A versioned Markdown configuration lineage used to create and run agents. Predefined templates are Platform Resources; custom templates belong to one Organization.
_Avoid_: prompt, preset

**Template Key**:
An immutable, server-generated opaque identifier for a Template lineage, normally formatted as `tpl-` plus 12 lowercase hexadecimal characters. The key is used in URLs and API lookups; it is not derived from or managed through the display name.
_Avoid_: template slug, editable identifier

**Template Version**:
A numbered configuration within a Template lineage. An Agent pins a specific version rather than following the latest automatically.
_Avoid_: template revision

**Template Check**:
An automatic reading of the saved text of a Template, or of an Agent's Override Draft, that finds its Template Conflicts. It changes nothing and never holds up saving or publishing.
_Avoid_: template validation, lint, review

**Template Conflict**:
A line of a Template or Override Draft that tells an Agent to do something a platform rule forbids, or not to do something it requires. Platform rules are the sections Agent Barn adds to an Agent's instructions, and they win. The people who manage the Template, or may edit the Agent, can dismiss one, which hides it until the quoted text is gone.
_Avoid_: error, violation

**Agent Template Override**:
An Agent-scoped version lineage containing private customizations of a Template. Its versions are available only through that Agent and can be selected independently of the shared Template lineage.
_Avoid_: per-Agent prompt, unversioned override, shared fork

**Agent Template Override Version**:
A published immutable full snapshot in an Agent Template Override lineage, including Template metadata, behavior, and required-skill requirements. It retains the Override Source Version from which the Agent's private lineage originated.
_Avoid_: mutable override, shared Template Version, live prompt

**Agent Template Override Draft**:
The one mutable Agent-scoped working snapshot created from the Agent's exact active pinned shared Template Version or Agent Template Override Version for editing. It is not a Template Version, cannot be pinned or run, and remains independent of selecting or rolling back published versions; publishing freezes it as the next immutable Agent Template Override Version while retaining the active version's source lineage.
_Avoid_: pending version, live override, mutable history

**Override Source Version**:
The exact Platform or Organization Template Version from which an Agent Template Override Draft or Version was copied. It identifies the source lineage and baseline used to determine whether a newer source update is available; later private versions inherit this lineage from the active Override Version.
_Avoid_: parent template, base prompt, merge base

**Override Author**:
The user whose action created an Agent Template Override Draft or Version, retained as immutable provenance for published versions and shown with a pending draft so later editors can assess an in-flight change.
_Avoid_: current editor, Agent Creator, last viewer

**Agent Override Update**:
A user-initiated action that selects a newer direct Platform or Organization Override Source Version as the Agent's shared pin, leaving any existing Agent Template Override Draft untouched. A stopped Agent repins immediately; a running Agent applies the selection through Apply & Restart.
_Avoid_: merge, automatic sync, rollback

**Draft Template Version**:
An unpublished, in-progress next version of a template lineage. Platform lineages have one per lineage, editable only by a Platform Administrator and invisible to every Organization; Organization lineages have one per `(organization_id, template_key)`, editable by an Organization manager. A lineage has at most one Draft Template Version at a time; publishing it produces the next immutable Template Version in that lineage's scope.
_Avoid_: unpublished template, WIP template

**Template Restore**:
An action that seeds the Draft Template Version from any selected immutable published version of the same lineage. An Organization fork may select its own history or the source Platform history; publishing creates the next version in the draft's owning scope and never mutates or removes the selected historical version.
_Avoid_: version pointer switch, destructive rollback

**Fork Baseline Version**:
The Platform Template Version whose complete snapshot was copied into the current Organization Template version. It is stored with the organization row and changes when a Template Update or Template Restore adopts a Platform snapshot, including when a restore selects an older baseline.
_Avoid_: fork version, template merge baseline

**Template Update**:
The manual action that clones an origin's newer Platform Template snapshot—including content and required skills—into the next Organization Template Version. It intentionally replaces organization customizations; existing Agent pins remain unchanged.
_Avoid_: template merge, in-place sync

**Skill**:
A packaged set of UTF-8 agent instructions or references that can be assigned to an Agent or required by a Template. A retained Skill is a stable lineage; immutable content is stored in Skill Versions and every published version has one root `SKILL.md`. A custom lineage may be hard-deleted with its draft and versions when no Agent pins any version and no Template, Override, or fork-source reference remains.
_Avoid_: integration, tool, prompt blob

**Platform Skill**:
A Skill with no Organization or Agent owner. Platform Skills are managed by Platform Administrators and are visible to Organizations and Agents according to the additive visibility rules. The bundled aai-cli Platform Skills use isolated `aai-<integration>/SKILL.md` roots.
_Avoid_: built-in ZIP, shared Organization Skill

**Organization Skill**:
A Skill owned by one Organization and visible to that Organization's Agents. Organization managers can author drafts, publish versions, delete an unused custom lineage, fork visible Platform Skills, and explicitly apply source updates.
_Avoid_: global Skill, Agent Skill

**Agent Skill**:
A private Skill owned by one Agent and its Organization. It is visible only through that Agent's authorized scope; another Agent in the same Organization cannot see it. The Agent owner can delete the custom lineage when no Agent pins any of its versions.
_Avoid_: personal integration, shared Skill

**Skill Version**:
An immutable, self-contained snapshot of one Skill lineage's files and declarative provider metadata. Agent assignments and Template requirements pin a specific Skill Version and never follow publication automatically.
_Avoid_: mutable skill, latest skill pointer

**Skill Draft**:
The single mutable working snapshot for one Skill lineage. New Skills and forks start with a Draft and no published Version; publishing creates the next immutable Skill Version and clears the Draft.
_Avoid_: published version, ZIP upload

**Skill Lineage Deletion**:
The owning-scope operation that permanently removes a custom Skill's Draft, all Skill Versions, and their files. It is allowed only when no `AgentSkill` row pins any version and no Template, Agent Template Override, or fork-source reference remains; built-in `aai_cli` lineages cannot be deleted.
_Avoid_: version pruning, archive, soft-delete

**Skill Source Update**:
An explicit action that copies a newer direct source Skill Version into a fork. With no Draft it publishes immediately; with a Draft it replaces the Draft and leaves it unpublished. It never repins existing consumers automatically.
_Avoid_: automatic merge, live sync

**Playbook**:
An Organization Skill whose content was produced by a Playbook Extraction from one source Agent's work and then reviewed by a person. It is published, assigned, and required like any other Organization Skill; nothing about it is installed automatically.
_Avoid_: training, compiled config, template

**Playbook Extraction**:
One recorded run that reads a source Agent's Conversation Messages, Tool Calls, and long-term memories over a time window, asks a model for the recurring practices they show, and writes the result into an Organization Skill Draft for review. It is billed to the source Agent's model key and never publishes.
_Avoid_: training job, sync, import

**Organization Conventions**:
Rules every Agent in an Organization should follow whatever its role, such as time zones, approval before changes, and message format. A Playbook Extraction proposes them; people review them and add them to a marked section of Organization Templates' AGENTS.md. They are not a Skill.
_Avoid_: playbook, org prompt, global instructions

**Decision**:
One call in which a platform feature asks a decision model typed questions (yes/no, choice, score) about state derived from an Agent's data and gets calibrated answers back. It is billed to that Agent's model key. Which model answers is a Platform setting.
_Avoid_: classification job, LLM judgement, noul, predicate

**Agent Secret**:
An encrypted, provider-specific credential payload assigned to one agent so its runtime can access an external service. May hold its own encrypted content or reference a Shared Credential.
_Avoid_: skill, application secret

**Shared Credential**:
An encrypted, provider-specific credential payload owned by an organization and reusable across agents. Admins manage shared credentials; any org member can attach one to an agent.
_Avoid_: org secret, global credential

**Integration**:
An external service made available to an agent through an Agent Secret and runtime-specific configuration.
_Avoid_: credential

**Credential Isolation Policy**:
The Agent-specific choice of whether a tool Integration keeps long-lived provider credentials outside its runtime. It is independent of credential ownership; Agents sharing a Shared Credential can choose independently. New bindings default OFF, and running changes require explicit application and restart. See [Integrations](docs/features/integrations.md#optional-credential-isolation) for routing, applied generations and recovery.
_Avoid_: encryption toggle, Shared Credential setting

**Network Access Mode**:
An Organization's choice of how its Agents reach the internet. Off, the default, is directly. Watch is through the egress proxy, which records each Network Destination. Owners and Admins change it, and each Agent follows it from its next start. See [Agent egress proxy](docs/features/agent-egress.md).
_Avoid_: firewall, network policy

**Network Destination**:
A host an Agent connected to, or that the credential gateway contacted for it, recorded with how often and when while the Agent runs in Watch. Never a path, query, header or content. It is separate from the destinations anomaly detection reads from Tool Calls.
_Avoid_: visited URL, browsing history

**Organization MCP Server**:
A remote MCP server an Organization registers once, with one Organization-owned credential, an MCP Server Scope, and an optional tool filter, so its Agents can call the server's tools through their runtime's MCP client. Owners and Admins manage it. Agents reach it only through the credential gateway, so the credential never enters a pod. It is not an Integration or Shared Credential: no Agent Secret is created. See the [ADR](docs/adr/2026-11-10-organization-mcp-servers-are-gateway-only.md).
_Avoid_: connector, MCP integration, MCP credential

**Agent MCP Credential**:
An Agent's own credential for one Organization MCP Server: a token and headers for a token-based server, or the Agent's own OAuth sign-in. When present, the gateway uses it instead of the Organization's. Set by the Agent's editor; it changes whose account the Agent uses, not whether it may use the server.
_Avoid_: override token, personal MCP server

**Agent MCP Server**:
A remote MCP server added for one Agent only, with its own credential, by that Agent's Owners and Editors. Like an Organization MCP Server it is reached only through the credential gateway. It is listed only on its Agent, and no Organization setting turns them off.
_Avoid_: personal MCP server, private MCP server

**Restricted MCP Server**:
An Organization MCP Server that only Organization Owners and Admins may switch on or off for an Agent, or give an Agent its own credential for. An open one leaves both to the Agent's Owners and Editors.
_Avoid_: gated server, locked server

**MCP Server Scope**:
Which Agents may use an Organization MCP Server: All Agents in the Organization, or Selected Agents, meaning only those with an MCP Server Attachment.
_Avoid_: visibility, sharing

**MCP Server Attachment**:
One Agent's opt-in to a Selected Agents Organization MCP Server. It is kept when the server's scope changes, and it has no effect while the scope is All Agents.
_Avoid_: binding, subscription

**Sync Provider**:
A storage service an Organization can connect so Agent Barn keeps an "Agent Barn" folder there, implemented as a Sync Provider Plugin. OneDrive is the first. See [Sync providers](docs/features/sync-provider/README.md).
_Avoid_: storage integration, Platform

**Sync Provider Connection**:
An Organization's connection to one Sync Provider: for OneDrive, one SharePoint site through the platform Microsoft app. An Organization has at most one open (pending or active) connection across all providers. It is not an Integration: no Agent is ever given the provider's credentials.
_Avoid_: OneDrive integration, SharePoint integration, OneDrive Sync Connection

**Agent Folder**:
An Agent's own folder inside the Organization's "Agent Barn" folder at its Sync Provider. It is named after the Agent and kept in step with the Agent's files by File Sync. Retiring (deleting) the Agent deletes its folder at the provider; stopping the Agent leaves it in place. Disconnecting the Sync Provider deletes every Agent Folder.
_Avoid_: OneDrive folder, agent drive, agent share

**File Sync**:
The two-way copying between an Agent's volume and its Agent Folder. The Agent's version always wins, and nothing done at the provider ever deletes a file on the volume. Each Agent has a File Sync switch, on by default: turning it off keeps the Agent Folder but stops syncing it, and an Agent created with it off gets no folder. An Agent's File Sync status is one of: not connected, turned off, setting up, throttled, waiting for the next restart, not syncing, or synced ([Sync providers](docs/features/sync-provider/README.md#status)). See the [ADR](docs/adr/2026-10-21-agent-file-sync-through-sync-provider.md).
_Avoid_: sync (unqualified), backup, mirror

**Sync Category**:
How File Sync treats one path on an Agent's volume.
- `work` and `memory` files sync both ways.
- `config` files (rebuilt from the Template at every start) and `skills` are read-only at the provider: a user's edit is undone.
- `never` paths (credentials and runtime machinery) are never copied.
_Avoid_: sync rule, file type

**Conversation Message**:
An inbound or outbound chat message ingested from an agent runtime and associated with a channel, direct message, session, and optional thread.
_Avoid_: conversation

**Shared Transcript**:
An immutable public snapshot of a contiguous range of one Agent's Conversation Messages from one location: a Web Chat thread, a channel, a direct message, or a thread. The sharer previews it and may exclude individual messages before sharing. It holds messages only, never Tool Calls. Senders other than the Agent appear as numbered participants, except that a Web Chat sharer may show their own name. Later messages, edits, or deletions in the source never change it; only its title may be edited. It belongs to the Organization, not the sharer, and outlives the sharer's Membership.
_Avoid_: shared conversation, published conversation, public chat

**Share Link**:
The unguessable public URL through which anyone, without signing in, reads one Shared Transcript. It stays live until revoked. The sharer, an Organization Owner or Admin, or one of the Agent's Agent Owners can revoke it. Restoring reopens the same link: an Owner, Admin or Agent Owner may restore any; the sharer only a revocation they made, and only while they may still share from that Agent. A Platform Administrator's takedown is a revocation that can't be restored; deleting the Agent also ends it for good. Suspending the Organization is meant to make it unavailable only for as long as that lasts (not yet enforced: Organization suspension is not implemented). Sharing is always allowed; there is no Organization switch.
_Avoid_: public link, publish link

**Telemetry Event**:
A runtime-originated operational fact received through Ingest and used to maintain product activity records such as Conversation Messages and Tool Calls.
_Avoid_: domain event, outbox message, audit event

**Tool Call**:
An ingested record of one external tool execution by an agent, with pending, success, or error status.
_Avoid_: integration call

**Business Action**:
A content-free record of one aai-cli or gog command an Agent ran, derived from a Tool Call at Ingest. It carries the command's integration (the aai-cli command group, such as `jira` or `microsoft`, or `google-<service>` for gog, such as `google-gmail`, distinct from an **Integration**), its resource and verb, whether it writes, its **Outcome Type**, and a SUCCESS, ERROR, or UNKNOWN status inferred from the command's result. It stores no arguments and no results.
_Avoid_: event, activity, tool call

**Outcome Type**:
The kind of business result a write Business Action produces, such as `PULL_REQUEST_OPENED` or `RECORD_UPDATED`, with default minutes of value that an Organization may override. A write without an Outcome Type, or with one no longer in the catalogue, is unclassified and never valued. A classified write is valued only when it succeeded. With `UNKNOWN` status it is unverified, and with `ERROR` status it is failed.
_Avoid_: action type, category

**Anomaly**:
Something an Agent did that was unusual for that Agent: a rate well above its normal (model tokens or calls, tool calls, failed tool calls, writes), an hourly cap passed, or the first use of a tool, integration, integration action or destination in its baseline window. A rate Anomaly lasts while the deviation does; a first use is a single moment. Recorded only while anomaly detection is on for the platform, allowed by the Organization's Tier, and not turned off by the Organization. See [`anomaly-detection.md`](docs/features/anomaly-detection.md).
_Avoid_: alert, incident, event

**Baseline window**:
The 14 days before the hour an anomaly check judges, from which an Agent's normal is learned: the median and spread of each rate over its active hours, and what it used. It slides with every check.
_Avoid_: training period, history

**Request**:
One piece of work asked of an Agent: an inbound Conversation Message, from a person on any Platform or through Web Chat, or a Webhook Invocation. Scheduled runs are not Requests, though their Tool Calls and spend still count toward an Agent's per-Request figures. See [`business-value.md`](docs/features/business-value.md#organization-activity).
_Avoid_: Task, job, conversation

**Domain Event**:
An immutable, typed business fact that occurred at Platform or Organization scope and may be handled internally by Agent Barn.
_Avoid_: outbox row, telemetry event, audit log

**Event Scope**:
The boundary within which a Domain Event occurred: Platform or Organization. Organization-scoped events identify exactly one Organization; Platform-scoped events identify none.
_Avoid_: default Organization, global tenant

**Outbox Message**:
The durable PostgreSQL record of a committed Domain Event that represents publication intent without depending on a broker-specific transport.
_Avoid_: domain event, queue message, webhook event

**Actor Identity**:
The typed principal responsible for a Domain Event, such as a Membership, User, System process, or Runtime.
_Avoid_: user ID, owner, creator

**Subject Identity**:
The typed resource or entity that a Domain Event is about.
_Avoid_: agent ID, target, object

**Event Payload**:
The bounded, secret-safe JSON object carrying event-specific domain data for a Domain Event.
_Avoid_: serialized model, database row snapshot, metadata

**Event Delivery**:
A durable, handler-specific delivery record for one Domain Event and one intended Event Handler. Its lifecycle is pending, enqueued, processing, succeeded, or dead-lettered; retry attempts do not define its identity.
_Avoid_: retry attempt, outbox message, failed event

**Dead-lettered Event Delivery**:
An Event Delivery that reached terminal failure and has no automatic retry remaining.
_Avoid_: failed event, failed message

**Event Handler**:
A named internal consumer of one or more Domain Events, with a stable identity used for delivery tracking and idempotency. Event Handler names are durable contracts once Event Deliveries can reference them.
_Avoid_: worker, callback, subscriber

**Security Audit Record**:
A durable, immutable compliance artifact that records a security-relevant fact, usually produced as a projection from a Domain Event. It survives deletion of the Organization, user, Membership, Agent, or other subject it describes.
_Avoid_: domain event, audit event, log line

**Ingest**:
The separately served, authenticated telemetry path through which agent runtimes report conversation messages and tool-call state to Agent Barn.
_Avoid_: webhook

## Relationships

- An **Organization** has many **Memberships**, **Agents**, Organization/Agent-private **Skills**, and **Shared Credentials**; Platform Skills are global resources visible through additive scope rules.
- An **Organization** has one immutable **Organization Creator**, and creation grants that user the initial Organization Owner **Membership**.
- **Platform Oversight Data** may describe Organizations and their resources but never establishes an Active Organization or grants Organization authority.
- A **Membership** links one user to one **Organization** with one **Organization Role**.
- An **Organization Role** grants **Permissions** for Organization capabilities.
- An **Agent Access Role** grants **Permissions** for one Agent aggregate.
- An **Agent** belongs to one **Organization**, has one original **Agent Creator**, pins one active shared **Template Version** or **Agent Template Override Version**, uses one **Runtime**, and owns zero or more **Communication Connections** and **Agent Webhooks**.
- Each **Communication Connection** belongs to one **Agent**, targets one **Platform**, and is interpreted by that Platform's **Platform Plugin**.
- A **Communication Connection** on a mailbox-addressed **Platform** holds at most one active **Agent Email Address**.
- An **Agent** holds at most one non-retired Telegram-type **Communication Connection**, on `telegram` or **Agent Barn Telegram** but not both, because a Runtime runs one Telegram adapter. A disabled Connection still counts; it must be removed before the Agent can take the other type.
- A WhatsApp **Communication Connection** belongs only to an **Agent** that is not a **Bot**, on Hermes or OpenClaw, and holds no credentials: the phone is linked from the running Agent, and the session stays on the Agent's PVC.
- A Telegram account has at most one active **Telegram Account Linking** to an **Agent Barn Telegram** Connection, and each link records the Membership that issued it.
- Each **Agent Webhook** belongs to one **Agent** and owns zero or more **Webhook Invocations**.
- Each **Webhook Invocation** may submit one **Agent Trigger Job** per dispatch generation.
- An **Agent** has one current **Configured Model** and may have **Observed Model Usage** for multiple models over time.
- A **Membership** may have **Agent Access** to many Agents, and each relationship carries one **Agent Access Role**; creating an Agent grants its creator explicit Agent Owner access without transferring Organization ownership.
- An **Agent** has one **Agent General Access** setting whose Permissions combine with (never subtract from) explicit Agent Access grants.
- A **Parent Agent** holds up to five **Bots**, all on its Runtime and in its Organization. A **Bot** never holds Bots, counts toward the Organization's Agent limit, and connects Platforms through its own bot installs, including Platforms its **Parent Agent** also uses.
- An **Agent** has zero or more **Agent Restore Points**, each capturing its persistent volume at one instant. They exist only after the Agent has run at least once, and they are destroyed when the Agent is deleted.
- A **Template Version** may require multiple immutable **Skill Versions**.
- A **Playbook Extraction** reads one source **Agent** and writes into one **Organization Skill**'s **Skill Draft**; a **Playbook** may be refreshed by later extractions from the same or other Agents.
- A **Platform Skill** has no owner; an **Organization Skill** belongs to one Organization; an **Agent Skill** belongs to one Agent and retains its Organization for tenant isolation.
- An **Agent** can see Platform Skills, its Organization's Skills, and its own Agent Skills, but never another Agent's private Skills. Agent assignments and Template requirements pin exact Skill Versions.
- A custom **Skill Lineage** can be hard-deleted from its owning Platform, Organization, or Agent scope only when no Agent pins any of its versions and no Template, Override, or fork-source reference remains; the delete cascades the lineage's own Drafts, Versions, and files.
- A Platform Template lineage has at most one **Draft Template Version**, authored only by a **Platform Administrator**; publishing it exposes the next Platform Template Version to every Organization.
- A **Platform Administrator** can restore an immutable Platform Template Version into a Platform draft; an Organization member with template management permission can restore an Organization version or a Built-in source version into an Organization draft. Both forms of **Template Restore** preserve published history and existing Agent pins.
- An Organization Template fork tracks a **Fork Baseline Version**; the first fork is Organization v1 and a **Template Update** clones its origin's newer Platform Template snapshot into the next organization version.
- Editing an Agent's Template from the Agent's own screen creates or updates one **Agent Template Override Draft** as a snapshot of the exact active shared Template Version or Agent Template Override Version, retaining its **Override Source Version** lineage; other Agents and the shared source lineage are unaffected. Selecting or rolling back a published version does not modify or discard that draft.
- Publishing the draft validates it and creates the next immutable **Agent Template Override Version** without changing the Agent's pin. Selecting a published shared or Override Version changes the active pin immediately for a stopped Agent; a running Agent uses the explicit **Apply & Restart** workflow, which stops, selects, and starts it without a pending pin.
- An **Agent Template Override** tracks one **Override Source Version** from a Platform or Organization Template lineage. An **Agent Override Update** copies a newer source snapshot into the draft, replacing local override changes; publishing preserves earlier versions for rollback.
- Each Agent Template Override Draft or Version exposes its **Override Author** to users with Agent visibility; published version provenance is immutable.
- An **Agent** may have multiple **Skills** and **Agent Secrets**.
- An **Organization** has zero or more **Organization MCP Servers**. An Agent may use a server when the server is enabled and either its **MCP Server Scope** is All Agents, or the scope is Selected Agents and the Agent has an **MCP Server Attachment** to it.
- An **Agent** has zero or more **Agent MCP Servers**, which it may use while they are enabled and its Organization allows them. Their identifiers never match an Organization MCP Server's.
- Agent runtimes send **Telemetry Events** through **Ingest**, where they become **Conversation Messages** or **Tool Calls**.
- A **Domain Event** has one **Event Scope**. A committed Domain Event is persisted as one **Outbox Message** and may have many **Event Deliveries**, one per intended handler.
- A **Security Audit Record** may be produced from a **Domain Event**, but it is not itself the Domain Event.

## Flagged ambiguities

- The API field `agent_type` represents the **Runtime**, while product documentation uses “runtime.” Treat Runtime as the domain term; changing the API field requires a compatibility decision.
- The persisted field `openclaw_msg_id` stores the runtime-external message identifier for both OpenClaw and Hermes messages. Its name is narrower than its current meaning.
- “Integration” is sometimes used for both the external service and its credential. Use **Integration** for the service and **Agent Secret** for the stored credential payload.
- “Bot” names both a **Bot** (an Agent inside a Parent Agent) and the bot account or app installed on a Platform for a Communication Connection. Use **Bot** for the Agent and "bot install" for the Platform account. The Slack settings "Bot access" and "Allowed bots" are about Slack bot accounts, never Bots.
- “Owner” names both an Organization Role and a default Agent Access Role. Use **Organization Owner** for tenant governance and **Agent Owner** for full authority over one Agent.
- “Restore” names two unrelated actions. **Template Restore** seeds a Draft Template Version from an earlier published version and is additive — it never destroys anything. Restoring an **Agent Restore Point** replaces an Agent's volume contents in place and is destructive. Always qualify which one is meant; never write “restore” unqualified.

**Workflow**:
An Organization-owned repeatable plan, explicitly saved before execution. Its
ordered steps describe goals and required inputs. A Workflow is not tied to an
Agent; Agents run it.
See [Agent workflows](docs/features/agent-workflows.md).
_Avoid_: Agent Skill, native scheduled job, Playbook, Agent-owned workflow

**Workflow Run**:
One Workflow Version executed by one Agent, chosen when the run starts. The Agent
runs every step of that run and governs who may see and act on it.
_Avoid_: owning Agent, workflow instance

**Default Agent**:
The Agent a Workflow preselects when a run is started. It grants no access and
the person starting the run may choose another.
_Avoid_: owner, assigned Agent

**Workflow Version**:
An immutable saved snapshot of a Workflow. Editing and saving appends a new
version; a future run pins the version it starts with.
_Avoid_: mutable draft, runtime session

**Workflow Approval Request**:
One exact command a workflow step's Agent asks a person to allow or refuse,
recorded with its run, step and attempt. Each time the Agent asks again is a new
request.
_Avoid_: chat approval, approval prompt, pending approval

**Approval Decision**:
One person's Approve or Decline on one Workflow Approval Request; a Decline may
carry verbatim guidance. A late Decision does not release the command; it
continues the step's session with that context, and the Agent may ask again.
_Avoid_: grant, verdict, allowlist entry

**Approval Notice**:
A Slack direct message telling one person that a Workflow Approval Request or a Step
Approval waits for a decision: the Slack user chosen on a Workflow (under Send
approval requests), or the run's initiator through their Slack Link. It shows the
workflow, Agent and step (and time left for a command), never the command or what to
check, and links to the run, where the person decides if they hold `agent.update` on
the run's Agent. Agent Barn sends and updates it; it records no Approval Decision.
_Avoid_: approval DM button, Slack approval, notification decision

**Awaiting Approval**:
The run state in which the run waits for a person: either a step's session has
been stopped with a Workflow Approval Request unanswered, or the run reached an
Approval Step. Nothing runs while it waits; a late Approval Decision continues the
same session, and a Step Approval decides what happens next.
_Avoid_: suspended, waiting session, resume

**Approval Step**:
A step of a Workflow that a person decides on instead of an Agent running it. It
follows an Agent step, whose result the person approves, sends back with notes or
rejects.
_Avoid_: review step, gate, checkpoint

**Step Approval**:
One round at an Approval Step and the person's decision in it: approve, request
changes (the step before runs again with their notes, then the next round opens)
or reject (the run ends as Rejected). Distinct from an Approval Decision, which
answers one command.
_Avoid_: review, sign-off, Approval Decision

**Agent Artifact**:
An immutable published file owned by one Organization and Agent, with PostgreSQL
metadata and private Garage/S3 bytes. Workflow provenance is optional. Consumers
pin its exact artifact ID and SHA-256; signed download links are temporary bearer
access, not file identity. See [Agent artifacts](docs/features/agent-artifacts.md).
