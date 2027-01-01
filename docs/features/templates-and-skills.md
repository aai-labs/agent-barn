# Templates and Skills

## Read when

Read before changing template versioning, predefined template seeding, template Markdown fields, Agent Template Overrides, required skills, skill versioning, skill file storage, skill provider requirements, or agent skill mounting.

## Role in the system

Templates provide versioned agent configuration; Skills provide packaged instructions and references. A template version can require skills, while each agent pins a template version and carries its own explicit skill assignments. Built-in catalogue content is a platform/global resource rather than belonging to a customer Organization.

## Template invariants

- Every template lineage has an immutable `template_key`. New custom and Platform Template lineages receive a server-generated opaque key in the `tpl-<12 lowercase hex>` format; the display `template_name` is not unique. Existing key values are preserved during the slug-to-key migration, and persisted Agent pins remain attached to the same template rows.
- Predefined templates are global platform resources in the `platform_template` table (no `organization_id`), seeded once at startup. Custom templates and org forks of predefined templates are organization-scoped in `agent_template` (`organization_id` NOT NULL).
- `platform_template` uniqueness is `(template_key, version)`. `agent_template` uniqueness is `(organization_id, template_key, version)`.
- Template visibility is unified: an organization sees global `platform_template` rows plus its own `agent_template` rows. Repository resolution checks the organization's lineage first, so an org fork shadows the platform lineage until the organization explicitly applies a Template Update.
- Agents pin an exact template version via one of two mutually-exclusive FKs: `platform_template_id` (global predefined) or `agent_template_id` (org-scoped custom/fork). A CHECK constraint ensures exactly one is set, restoring DB-level referential integrity. Publishing a later version does not move existing agents.
- Every Organization Template lineage has at most one mutable Organization Draft Template Version (`agent_template_draft`, unique on `(organization_id, template_key)`). Content and required-skill edits are draft-gated: `POST /{template_key}/draft` seeds a draft from a selected published version or the latest, `PATCH /{template_key}/draft` edits it, and `POST /{template_key}/draft/publish` writes the next immutable `agent_template` version and clears the draft slot. Creating a template starts a draft; its first publish is version 1. Publishing preserves omitted content and preserves required skills unless replacements are supplied. Publishing does not block on `in_use`; live-agent references only block lineage deletion.
- Drafting from a platform predefined template creates the first organization snapshot at **Org v1** on publish, regardless of the platform version. The fork baseline is recorded on the draft when it is seeded and copied verbatim on publish, so a platform publish landing mid-draft cannot change the baseline the author actually copied. The row stores the original platform source ID, the current platform baseline ID, and the denormalized baseline version. Later organization edits publish Org v2, v3, and so on. Organization Template reads expose the lineage-level `platform_update_available` result of comparing the latest organization version's baseline with the latest published platform version; the same result is used across version history so selecting an older version cannot change update availability. The Org Template UI labels the row as an Organization fork rather than a Built-in template. The seeder only bootstraps missing platform lineages; org forks are never clobbered.
- Template name, key, and source remain stable across versions. Template content consists of the configured Markdown artifacts: soul, identity, user, tools, agents, boot, bootstrap, and heartbeat.
- Required-skill associations are stored in `agent_template_skill` (org-scoped), `agent_template_draft_skill` (org draft), `platform_template_draft_skill` (platform draft) and `platform_template_skill` (global), mirroring the template split.
- A lineage's default version history is its own: `GET /{template_key}/versions` returns the organization's `1..N` sequence once any organization row exists, and falls back to the platform lineage for a key the organization has never edited. Organization callers can request `include_platform=true` to inspect both scopes for recovery; rows retain distinct IDs and `organization_id`, even when their version numbers collide. `get_shared_versions` supplies both scopes for this opt-in history and the Agent configuration selector.
- AF-253 Agent Template Overrides are Agent-scoped snapshots, not Organization Template rows. They copy the complete source version—including metadata, all eight Markdown artifacts, and required-skill requirements—into an Agent-owned draft/version lineage when a draft is created. A later direct source update repins the Agent to the newer shared Platform or Organization version without mutating an existing Override Draft; the accepted draft/publish/select/restart contract is documented in the AF-253 feature changelog.
- Each required-skill row carries a nullable `group_key`. `NULL` means the skill is standalone and AND-required (must be assigned). Rows sharing a non-`NULL` `group_key` on the same template form an "at least one of" group: at hire/update time at least one member must be assigned, and an agent can never be updated down to zero assigned members in a group it once had one in. A skill cannot be both standalone and a group member on the same template version (enforced at the API layer). `TemplateCreate`/`TemplateUpdate` accept groups via `required_skill_groups` (list of `{group_key, skill_ids}`) alongside the existing `required_skill_ids` for standalone skills.

## General Purpose working agreement

The General Purpose seed owns all eight Markdown artifacts in
`api/domains/templates/predefined/seeds/general-purpose/`, including its own
`agents.md`; specialist templates and shared defaults keep their existing behavior.
Its instructions define a team coworker that gathers authorized context, completes
agreed work, verifies results, checkpoints multi-step work on its Task, recovers ordinary
failures and communicates useful progress. Explicit authorization carries through
the agreed scope; runtime approval controls and audience permissions still apply.
Listening supplies context, not unrestricted authority to execute tasks.

Long analyses should produce editable reports with short chat summaries. Recurring
work requires an agreed purpose, scope, delivery destination, cadence/timezone and
end or review condition; silence alone is never a reason to send a message. The
seed starts with no heartbeat checklist or bootstrap questionnaire, and tool
instructions refer to actual exposed capabilities rather than assumed tool names.

This is instruction content, not a new task runner, credential recovery service or
crash supervisor. The Agent's existing Task is its work record; it keeps no separate
work-note file, because files a turn writes are attached to its Task. Task titles,
notes and files are readable across the Organization, so the agreement keeps private
source content out of them. `BOOT.md` only reconciles unfinished Tasks and notes what
it finds: startup runs are not tracked as Tasks, so resuming work there would leave it
unrecorded. Memory uses the portable `memory/YYYY-MM-DD.md` and `MEMORY.md` names,
which Hermes maps to its own paths. See [Agent Tasks](agent-tasks.md) for the current
tooling boundary and [runtime and deployment](../architecture/runtime-and-deployment.md)
for scheduling and transport behavior.

Seed changes only affect initial creation of missing Platform Template lineages.
For existing installations, publish the reviewed content as a new Platform Template
Version through the draft flow, then explicitly update the selected Agent pins
(and restart running Agents through the existing apply flow). Organization forks
and Agent Overrides retain their snapshots until explicitly updated. Existing
`USER.md` is preserved at runtime startup, so changing the seed's user context does
not overwrite a running Agent's learned profile. Retain the prior Template Version
for rollback. Behavioral effectiveness requires the
[General Purpose pilot scenarios](../guidelines/testing.md#general-purpose-template-pilot);
loading and rendering tests alone do not establish model behavior.

Migration `49fac0fd2987` publishes the plain-schedule versions of the Documentation
Agent and Email Reminder templates in the same shape as the draft flow: it copies each
lineage's latest version, replaces its cron expressions with plain wording ("daily at
06:00", "every hour"), and inserts the next version with the same required Skill
Versions. Like a draft publish, it records no Domain Event and moves no pins. It skips
a lineage unless every old line is present. Its downgrade keeps the published versions,
because Agents, forked Templates and Restore Points may already refer to them.

Migration `d3f8b1a6c274` does the same for the Code Reviewer, Documentation Agent, Email
Reminder, Jira Task Helper and Scrum Master, so they follow the platform rules: a scheduled
run with nothing to send ends with `NO_REPLY`, the Documentation Agent's weekly digest posts
nothing when nothing shipped, and the Jira Task Helper asks one question and states small
assumptions in the draft instead of sending a list. Their `BOOT.md` names `NO_REPLY` as the
only silent reply.

Migration `b7d2e4f9a136` does the same for General Purpose: its line about updating "within
about three minutes" now asks for one start message when work will take more than about a
minute, then an update only for real news and at most once every 10 minutes, matching the
[progress messages](../architecture/runtime-and-deployment.md#progress-messages) limits.

The shared defaults (`seeds/_defaults/agents.md` and `DEFAULT_AGENTS_MD`) say never to keep
credentials, even when asked, and have no heartbeat section. The default `USER.md` leaves
unclear requests to the platform rules, and the default `BOOT.md` names `NO_REPLY` as the
only silent reply. Templates already published keep their own text.

## Skill invariants

- Skills have three additive scopes: Platform (`organization_id IS NULL`, `agent_id IS NULL`), Organization (`organization_id` set, `agent_id IS NULL`), and Agent (`organization_id` and `agent_id` set). An Agent can see Platform Skills, its Organization's Skills, and its own private Skills; another Agent's private Skills are never visible.
- Platform Skills are global resources. The checked-in aai-cli bundle mirrors [`aai-cli/bundled/skills`](https://github.com/aai-labs/aai-cli/tree/main/bundled/skills): each `aai-<integration>/` directory contains exactly one root `SKILL.md` plus optional reference files. `aai-google-workspace` is the one local exception: it documents gog rather than aai-cli, so it has no upstream counterpart. `api/domains/agents/aai_cli_skills/bundled/skills/` is the bootstrap source; the database is canonical after seeding. Startup makes one exception: when a built-in's latest published `SKILL.md` has no YAML frontmatter `description` (OpenClaw skips such a Skill with `description is required`), the seeder appends the bundled tree as the lineage's next version and sets the lineage's description and required providers to the bundle's. Publishing a built-in draft whose `SKILL.md` has no frontmatter `description` is rejected with HTTP 400, so the repair never supersedes a Platform Administrator's edit. This repairs lineages migrated from the pre-Skill-Library `aai-cli/<provider>_skill.md` archives. It never touches a loadable version and never moves a pin: Agents that mount the built-in implicitly get the repair on their next start, while Agents and Templates pinned to the old version keep it until they are repinned.
- A Skill row is a lineage: stable identity, display name, immutable slug, scope, and mount directory. Content lives in `skill_version` rows, each owning a flat set of UTF-8 `skill_file` rows. Every published version contains exactly one root `SKILL.md`; all other paths are relative to that Skill root. ZIP bytes are migration input only and are not steady-state storage.
- Every lineage has at most one mutable `skill_draft`. New Skills and forks start with a draft and no published version. Publishing copies the draft into the next immutable version, applies staged description/provider metadata, and clears the draft. Reopening an editor loads the draft’s files and staged metadata together. After saving, **Review draft** opens the saved version for review; publishing still requires a separate confirmation. `PATCH /{skill_id}` only renames an owned lineage; content and metadata changes are draft-gated.
- Platform administrators can create, edit, publish, rename, and delete unused custom Platform Skill lineages. Organization managers can create, edit, publish, rename, and delete unused custom lineages or individual versions only for Organization-owned Skills; Platform Skills are visible read-only to Organizations and can be forked. Agent owners can perform the same lifecycle operations for Agent-private Skills through the Agent-scoped routes.
- `GET /{skill_id}/versions` lists a lineage's history newest-first; `GET /{skill_id}/versions/{version}` returns one immutable snapshot and its files. A version cannot be deleted if it is the last version, pinned by an Agent, required by any Template/Override, or referenced as a fork source.
- `DELETE /{skill_id}` hard-deletes a custom Skill lineage together with its draft, versions, and files when no `AgentSkill` row pins any version and no Template, Override, or fork-source row references the lineage. Built-in `aai_cli` lineages cannot be deleted; these external references must be removed before lineage deletion. The operation is available only in the lineage's owning scope.
- A [Playbook Extraction](playbooks.md) writes Organization Skill content without a person editing it: either a new custom lineage with an initial draft, or the next draft of an existing Organization-owned custom lineage that has no pending draft. It never writes to Platform, built-in, or Agent Skills and never publishes. The Skill's page names the run as its Playbook source for people who can manage Skills.
- Forks are independent lineages. An Organization or Agent fork records the exact source `(skill_id, skill_version)` on its draft/version. If no draft exists, Apply Update copies the newest direct source and publishes immediately; if a draft exists, Apply Update replaces its files and metadata and leaves it unpublished. Existing consumers never repin automatically. Direct consumers explicitly select a newer published version.
- Agents and Templates pin immutable Skill Versions. Template and Override association rows store `(skill_id, skill_version)`; Agent assignments store `agent_skill.pinned_version`. Publishing never moves an existing pin. `AgentCreate`/`AgentUpdate` accept optional `skill_versions`; omitted assignments pin the latest version at apply time.
- Skill files are UTF-8 text. Paths are validated for traversal, absolute paths, archive metadata, disallowed characters, case-insensitive duplicates, and per-file/total size caps (`api/domains/skills/files.py`). Legacy custom entry paths migrate deterministically to `SKILL.md`; missing or ambiguous Markdown candidates abort with repair guidance.
- Runtime materialization prefixes files with each Skill's isolated slug directory. Hermes writes them beneath `/workspace/skills` and registers that tree in `skills.external_dirs`; OpenClaw writes them beneath `/home/node/.openclaw/workspace/skills`. The manifest includes the exact Agent-pinned version and reports path collisions instead of silently overwriting content.
- `tools_pointer` is a curated Platform/aai-cli pointer or a derived pointer for custom Skills. It always references `./skills/<skill-root>/SKILL.md`, so renaming a lineage never moves its files or invalidates its entry path.
- Agent create/update validates declared `required_providers` against Agent Secrets. Skills never grant permissions, tools, or secrets; provider requirements are declarative integration metadata. Eligible aai-cli Skills with a supported configured provider may still be auto-mounted, but that does not create an explicit assignment.
- Template-required skills must be explicitly present on the Agent: standalone required skills must all be present; for a required-skill group, at least one member must be present.
- A required Skill must be pinned to the Template's exact required version, and that match is enforced where the pin becomes live: Agent create, Agent update, and Template Version selection. Because the check runs against the assignments the request *ends up with*, a Template Version and the Skill pins it requires can and must travel in one request; neither is accepted alone when they disagree. Authoring an Agent Template Override is not such a moment — publishing an Override Version does not activate it — so Override draft save and publish validate presence, visibility and provider requirements only, and may record a required version above the Agent's current pin. A group member becomes individually required only when it is the sole assigned member of that group.

## Authorization invariants

- Template list, lineage, detail, version-history and draft-read APIs require the Organization Permission `template.read`; draft create/edit/discard/publish and lineage deletion require `template.manage`.
- Organization Skill list and detail APIs require the Organization Permission `skill.read`; Organization Skill create, update, draft, publish, source-update, fork, version deletion, and unused-lineage deletion require `skill.manage`. Platform Skill APIs require Platform Administrator authority. Agent-private Skill APIs require the corresponding Agent Access Permission and never expose another Agent's private lineages; private-lineage deletion requires Agent update access.
- The fixed Organization Member Role can read and use Organization Templates and Skills but cannot mutate their shared definitions. The UI preserves read-only drawers for Members and hides create/edit/delete controls; Organization Owner/Admin receive management authority.
- Permission checks remain at user-facing service boundaries. Internal Agent workflows may resolve visible Templates and Skills directly after enforcing the Agent action Permission, so Member Agent creation and configuration do not require shared-definition management authority.

## Relationships and boundaries

Template services own lineage/version behavior and user-facing Permission enforcement. Skill services own file validation, version/draft/source-update behavior, deletion safety, and user-facing Permission enforcement. Agent services enforce the combined assignment contract during create, update, and repin, then materialize pinned versions at start. Association tables currently live in the Agents domain, so changes to template-skill or agent-skill relationships cross all three domains.

## Primary flows

### Publish a template version

Validate referenced skills, create the next immutable custom version, copy omitted fields and retained requirements, then expose it as the latest lineage version. Existing agent pins remain unchanged.

### Apply a Template Update

For an organization fork with a newer Platform Template Version available, an explicit Template Update clones the complete newer platform snapshot—including content and required skills—into the next organization version. Organization customizations are intentionally replaced by the platform snapshot. The original fork origin remains intact, the stored platform baseline ID/version advances to the adopted platform version, and existing Agent pins remain unchanged.

### Restore built-in content to an Organization fork

The Organization picker orders published snapshots by creation time, newest first, because Platform and Organization versions have independent number sequences. Organization snapshots use ordinary `vN` labels; Platform snapshots carry a Built-in badge.

The Organization Template published-version picker distinguishes Built-in versions from Org versions by immutable record ID. Managers can select any published Built-in version and restore it as an Organization draft with `POST /{template_key}/draft?source_scope=platform&source_version=N`, even when Org vN shadows Built-in vN or no newer Platform version exists. The draft copies the complete selected Platform snapshot and its required Skills, preserves the original fork origin, and records the selected Platform version as its baseline. Publishing creates the next Organization version; earlier edits, Platform history, and existing Agent pins remain unchanged. Restoring an older baseline can make a Platform Update available again.

An explicit `source_scope=organization` selects only Organization versions. Omitting the scope preserves Organization-first resolution. Explicit scope selection never falls back to the other scope and cannot replace an existing draft; discard the draft before selecting a different source. Both scopes use Organization `template.read` for history and `template.manage` for draft authoring.

### Apply a source update to an Agent Override

An Agent Override may show an update only from the direct Platform or Organization lineage of its Override Source Version. The user explicitly selects the complete newer source snapshot as the Agent's shared pin; a stopped Agent changes pins immediately and a running Agent uses Apply & Restart. Source updates never mutate or merge local Override Draft edits, never publish an Override Version, and an unavailable source does not invalidate an existing self-contained Override snapshot.

### Add Organization Conventions to a Template

`POST /organizations/{organization_id}/templates/{template_key}/draft/conventions` with `{"rules": [...]}` (1–30 rules of at most 500 characters) needs `template.manage`. It gets or starts the Organization draft, as editing does, and merges the rules into a marked section of the draft's AGENTS.md, between `<!-- agentbarn:organization-conventions:start -->` and `<!-- agentbarn:organization-conventions:end -->` under `## Organization conventions`; the section is added after the existing text when absent. Rules already listed there are skipped regardless of case, spacing, and a trailing full stop, and people may edit the section between the markers. A draft with only one marker, or the end before the start, is refused with `409`. Required Skills and the draft's other content are unchanged, and the response reports `added` and `already_present`. Runtimes write AGENTS.md from the Template, so the rules reach Agents pinned to a published version that contains them; Agents on an Agent Template Override keep their own snapshot. [Playbook Extractions](playbooks.md) propose these rules.

### Select a Template Version for an Agent

The Agent configuration Template section sends the chosen version together with the required-Skill assignments and pins that version demands, so a Template Version that bumps a required Skill Version, or adds a requirement the Agent does not yet hold, applies in one request.

- Standalone requirements are pinned to the version the selected snapshot records, including when that is older than the Agent currently holds. A standalone requirement the Agent does not have is added at that version.
- A requirement group is left alone when an assigned member already sits at its required version; a member beyond that version is the caller's choice and is never pulled back. When no assigned member satisfies the group, one assigned member is moved. When no member is assigned at all, the author picks one and Apply stays disabled until they do.
- Pins that already match are not resent, so a Template switch is never judged against provider requirements belonging to a Skill Version the Agent does not use.
- Apply is disabled while a Skill being added declares a provider the Agent has no Secret for, because that assignment would be refused.

Every resulting version move and addition is listed in the Apply confirmation before anything is written. The Skills section keeps a template-required Skill's version read-only and points at this flow.

### Assign and mount skills

Explicit assignments are persisted after Agent visibility and provider requirements pass, each pinning the requested Skill Version or the latest published version at apply time. Agent start loads the assigned pinned snapshots, adds eligible supported aai-cli Skills, builds the runtime manifest with each Skill's isolated `aai-<integration>`/slug prefix, and appends pointers to the rendered tool context. Hermes reconstructs and explicitly discovers `/workspace/skills`; OpenClaw reconstructs `/home/node/.openclaw/workspace/skills`.

### Fork a built-in skill

An Organization manager can fork any visible Platform Skill, including a bundled aai-cli Skill, from its read-only detail page. `POST /{skill_id}/fork` creates an Organization-owned lineage with an unpublished draft containing the source's complete file tree and exact source-version reference. Agent owners can similarly fork a visible Platform or Organization Skill into an Agent-private lineage. The source remains immutable and existing pins never move. Apply Update either publishes the newest direct source immediately or replaces the current draft and leaves it unpublished for review.

### Delete a Skill lineage

From the owning scope, a manager can use `DELETE /{skill_id}` to permanently remove a custom Skill's draft, every published version, and all version files when no Agent is assigned any version of the lineage. Template and Agent Template Override requirements, and fork-source provenance, also block deletion so those resources are never silently invalidated. Built-in `aai_cli` Platform lineages remain protected. The API checks every `AgentSkill` row, including retained pins belonging to soft-deleted Agents, and the database cascades only the deleted lineage's own child rows.

### Delete a version

A manager can delete a published version only when it is not the last version and no Agent pin, Template/Override requirement, draft, or fork source references it. Platform versions are managed through Platform Skill APIs; Organization and Agent version deletion is scoped to the owning resource. Deleting an unreferenced historical version never affects Agents because runtimes mount exact pinned snapshots.

### Author Platform Templates

Platform Administrators use the Platform View's Platform Templates catalog (`/dashboard/platform/templates`) to manage one draft at a time for each global template lineage. Each lineage opens in its dedicated detail page (`/dashboard/platform/templates/{template_key}`), which can switch between every published version and show that version's metadata, Markdown artifacts, and required skills read-only. `Start draft` or `Continue editing draft` enters the draft editor. Selecting an older published version offers a Template Restore, which seeds the draft from that historical version; publishing creates the next immutable version rather than mutating history. New lineages start at `/dashboard/platform/templates/new`. The editor changes the template metadata, all eight Markdown prompt artifacts, and global required-skill selections. It never asks the author to supply or derive the template key. Saving keeps the draft unpublished; publishing creates the next immutable `platform_template` version and clears the draft. Existing organization and Agent pins remain unchanged until an organization explicitly applies a Template Update or repins an Agent.

### Template Checks

A Template Check looks for lines of a Template that conflict with the platform rules, the
sections Agent Barn adds to every Agent's instructions. Owners fix the line themselves,
with a suggested wording when there is a usable one; the check changes nothing and never
holds up a save or a publish. Built-in Templates are checked in the Platform View, an
Organization's own Templates in its settings, and an Agent's Override Draft on the Agent's
configuration page.

- **When.** Saving a new Template, saving a draft and publishing each queue a check of the
  current text, and so do adding an Organization's own rules to a draft and applying a
  Template Update. The key is a hash of the eight Markdown files, the platform rules and the
  prompts, so text already checked is not checked again, and text saved after a platform
  rule changed is. A failed check is queued again by the next save or by "Try again".
  "Check now" checks published text that no save has checked. Queueing and removing old
  results take one lock per owner and Template and read the current text under it, so of two
  saves close together the newer text keeps its check. Saving itself takes no lock.
- **An Agent's Override Draft.** Starting or saving the draft queues a check, through the UI
  or the connector. A published override has no check of its own, but a check still waiting
  when the draft is published is finished on the published text. Results and dismissals
  belong to the Agent, never to the shared Template it was copied from, and stay when the
  draft is published, so a new draft of the same text shows them again. Only people who may
  edit the Agent can see or use the check
  ([permissions](rbac/IMPLEMENTATION-BRIEF.md#agent-access-roles)).
- **How.** The worker sends the files and the rules to `openrouter/z-ai/glm-5.2` twice, merges
  the answers and drops a finding whose rule, file or quote does not exist. The Platform
  decision model then confirms or rejects each one. One usable reading is enough; with none,
  or when a finding can't be confirmed after a second try, the check fails. It never reports
  "no conflicts" for text it could not read. A quote that appears several times is reported
  at as many places as one reading names it.
- **Platform rules.** `rules.py` cuts each rule out of the text the runtime builders
  produce, with placeholders for links, and adds the sentence an owner sees. A rule that
  applies only to some Agents, such as those on Hermes, says so in that sentence.
- **Reading it.** `GET /platform/templates/{template_key}/check?source=draft|published`
  returns the status, an error code, and each conflict's file, lines, quote, rule and
  suggestion; `POST` starts a check. Both need a Platform Administrator. The same two under
  `/organizations/{organization_id}/templates` need `template.manage` there, so Members see
  no results, and cover only that Organization's own Templates. `published` is the latest
  version. `UNAVAILABLE` means the deployment has no `LITELLM_BASE_URL`, or OpenRouter has no
  key or its [platform features](llm-providers.md#the-connection) are off. Nothing is queued
  then, and a check already queued fails with `model_unavailable`.
- **Suggested wording.** The first model proposes text to put in place of the quote.
  `suggestion` is `null`, and the conflict is still shown, when there is none, when it is
  longer than 600 characters, when the decision model says it still breaks the rule, or when
  it contains a link placeholder from `rules.py` or a web address that is not in the quote.
  "Use this" replaces the quote in the open draft only; nothing is saved until the owner
  saves. With unsaved changes the suggestion is hidden when the quote no longer stands in as
  many places as in the saved text, or when it stands in several and the text just before it
  changed, because identical lines can have different suggestions. The conflict stays listed.
- **Dismissing.** `POST …/{template_key}/check/dismissals/{conflict_id}?source=` dismisses a
  conflict and `DELETE` undoes it, with the same permissions as the check. An `id` that is not
  in the current result is `404`. A dismissal is for everyone who manages the Template and
  covers its draft and published text. It matches a later finding when the file and the rule
  are the same and one quote contains the other, ignoring spacing, so identical lines in a
  file are dismissed together. It is deleted when its quote is in neither the draft nor the
  latest published version after a save, publish, discard or deletion. Words added around the
  quote do not end it. So a different line in the same file that contains the dismissed quote
  is dismissed too when it breaks the same rule, and is not named before publishing.
  `template_check_dismissal` keeps the quote and who dismissed it.
- **What is stored.** `template_check` keeps the owner, the hash, the conflicting quotes, the
  suggested wording, the model and the cost, never the rest of the text. Only results for the
  current draft and the latest published version are kept, and an Organization's go when it
  is deleted.
- **What leaves the platform.** The Template's eight files go to the model provider. The
  editor says so, also before the first save of a new Template and before an Agent's Override
  Draft is created. This includes Organizations that may not choose OpenRouter models for their
  Agents.
- **Cost.** The owner pays, from a LiteLLM key used only for its checks, limited to $20 per
  30 days and to the two models a check uses. An Organization's key is on its LiteLLM team, so
  its AI budget applies as well ([Costs](costs.md#template-check-attribution)). There is
  nothing to configure: the first check creates the key and stores it encrypted in
  `template_check_key`, and a later check replaces it if LiteLLM no longer knows it. Deleting
  the Organization records the key's hash in the same transaction and then deletes the key,
  through the [cleanup Agent Memory keys use](agent-memory.md#platform-memory-processing-model), so a key LiteLLM could
  not delete is tried again. Past either limit checks fail with `spend_limit_reached`, and
  saving and publishing still work. The limit and the model are set in
  `template_checks/constants.py`.

While there are unsaved changes the editor lists only the conflicts from the last save whose
quoted text is still there, so a warning never describes text that is gone. Dismissed ones can
still be shown and undone. The publish confirmation names the open conflicts, or says that the
check is loading or hasn't finished or that the text hasn't been checked, and never blocks
publishing. Delivery state is in
[`template-conflict-checks/CHANGELOG.md`](template-conflict-checks/CHANGELOG.md).

### Author Organization Templates

Organization managers author templates from Settings -> Templates (`/dashboard/{organization_id}/settings?tab=templates`), which lists every lineage the organization can see with its published version, draft status, source badge, and any available Template Update. Each lineage opens in its own page (`/dashboard/{organization_id}/settings/templates/{template_key}`), which switches between published versions and shows that version's metadata, Markdown artifacts, and required skills read-only. `Start draft` or `Continue editing draft` enters the draft editor; selecting an older published version offers a Template Restore, which seeds the draft from that historical version. New lineages start at `/dashboard/{organization_id}/settings/templates/new` and exist only as a draft until first publish. The editor changes template metadata, all eight Markdown prompt artifacts, and required-skill selections drawn from Platform and Organization Skills. Saving keeps the draft unpublished; publishing creates the next immutable `agent_template` version and clears the draft. Organization Members see the read-only published view without authoring controls. Existing Agent pins remain unchanged until an Agent is explicitly repinned.

The panel, editor and published view are the same components the Platform View uses, parameterized by `web/src/features/templates/scope.ts`; only the API base path, the hrefs, and the organization-only actions (lineage deletion and Template Update) differ.

## Source map

| Concern                             | Authoritative source                                                                                                      |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| Template model and DTOs             | `../../api/domains/templates/models.py`                                                                                         |
| Template versioning and seeding     | `../../api/domains/templates/service.py`, `../../api/domains/templates/predefined/`                                                                         |
| Template persistence                | `../../api/domains/templates/repository.py`                                                                                     |
| Template Checks                     | `../../api/domains/template_checks/`, `../../web/src/features/templates/components/template-check-panel.tsx`, `../../api/tests/integration/test_template_checks.py` |
| Skill model and DTOs                | `../../api/domains/skills/models.py`                                                                                            |
| Skill file path rules               | `../../api/domains/skills/files.py`                                                                                             |
| Skill versioning and CRUD rules     | `../../api/domains/skills/service.py`, `../../api/domains/skills/repository.py`                                                       |
| Skill manifest and collision check  | `../../api/domains/agents/aai_cli_skills/__init__.py`                                                                           |
| Built-in skill seeding              | `../../api/domains/skills/skill_seeder.py`, `../../api/domains/agents/aai_cli_skills/bundled/skills/`                         |
| Assignment enforcement and mounting | `../../api/domains/agents/service.py`, `../../api/domains/agents/scripts/hermes/start.sh`, `../../api/domains/agents/scripts/openclaw/init-openclaw.js` |
| UI template surface                 | `../../web/src/features/templates/` (scope-parameterized panel/editor/published view reused by both scopes via `scope.ts`)      |
| UI skill surface                    | `../../web/src/features/skills/` (scope-parameterized card-grid/list/detail/new, reused across all three scopes via `scope.ts`), `../../web/src/features/skills/components/skill-card.tsx` (shared card with optional Agent Add CTA), `../../web/src/features/agents/components/agent-skills-tab.tsx` (always-visible Agent assignment editor with debounced API search and infinite loading), `../../web/src/features/agents/components/agent-skill-detail-page.tsx`, `../../web/src/features/skills/components/platform-skills-page.tsx` |
| Tests                               | `../../api/tests/integration/test_templates.py`, `../../api/tests/integration/test_skills.py`, `../../api/tests/integration/test_agents.py` |

## Change impact

Template changes affect agent pinning/rendering, predefined seeds, required skills, UI template schemas, and existing-version behavior. Changes to predefined v1 requirements must account for already-pinned agents. Agent Template Override changes additionally affect Agent-owned snapshot persistence, source update discovery, pin selection, restart activation, rollback, and sibling isolation. Skill changes affect file path validation, version publishing, lineage/version-deletion protections, agent start manifests, provider requirements, templates, and the Skills UI; provider-requirement edits must account for existing assignments. Skill forking adds a built-in detail-page action and a `POST /{skill_id}/fork` contract; custom-lineage deletion adds scoped `DELETE /{skill_id}` contracts with cross-resource reference checks, while version deletion remains `DELETE /{skill_id}/versions/{version}`; and agents now pin an exact skill version (`agent_skill.pinned_version`, exposed on `AgentAssignedSkillRead`), so start-time mounting and the agent configuration Skills UI resolve and edit pinned versions. Verify all three domain test suites when their relationship changes. A platform section that is added, renamed or split in the runtime builders needs its entry in `../../api/domains/template_checks/rules.py`.

Required-skill *group* changes (the `group_key` column and the "at least one of" model) affect: agent create/update validation (group membership, the never-drop-to-zero grandfathering rule), predefined seeding idempotency (a group's seeded membership can be a subset when not all member skills exist yet), the hire dialog (multi-select group UI, gates Hire until a choice is made), the template editor (group authoring: create/add/remove member/dissolve), and the canonical Agent configuration page's Template selection flow (group choice re-derived against the new template's groups). Changes here must be verified against both `agent_template_skill` and `platform_template_skill` groups.
