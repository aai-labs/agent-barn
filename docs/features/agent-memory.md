# Agent Memory

## Read when

Read before changing whether an Agent may use long-term memory, who may turn it on, Memory Grants, or the rules that decide which memories an Agent recalls.

## Role in the system

Agent Memory gives an Agent long-term memory backed by a self-hosted Hindsight instance. It is a per-Agent setting, on by default for newly hired Agents where it is deployed, and adds to each Runtime's own memory (Hermes `MEMORY.md`/`USER.md`, OpenClaw `memory-core`); it never replaces it.

Delivery is staged; see [`agent-memory/CHANGELOG.md`](agent-memory/CHANGELOG.md). The opt-in, Memory Grants, gateway, per-start credentials, runtime plugins, and the memory UI are implemented. Opted-in Agents automatically recall and retain through Hindsight through the backend and gateway deployed by Helmfile.

## Memory data contract

- An Agent's memories are private to it by default. Each Organization's memories live in one Hindsight bank, `org-<organization_id>`; inside it, private memories carry `agent:<agent_id>` alone; shared writes carry `author:<agent_id>` and `scope:team`. Authorship never grants read access.
- Turning memory off stops the Agent recalling and retaining. Its stored memories are kept, and Agents granted access to them can still recall them, until the Agent is deleted.
- Deletion immediately removes the Agent's gateway access and its Memory Grants in both directions. Hindsight purging is asynchronous through a durable deletion tombstone; see [Deletion cleanup](#deletion-cleanup).
- Memories live outside the Agent's volume; an Agent Restore Point does not capture or roll them back.
- Memories are shared across all users of one Agent on purpose: a fact one person tells an Agent can be recalled in another person's session with that Agent.

## Implemented invariants

- A newly hired Agent starts with `agent.memory_enabled` on when Agent Memory is deployed (the API holds the memory settings key, which the chart sets only with `memory.enabled`) and its Organization's Tier includes Agent Memory; otherwise it starts off. A Bot starts off. Agents hired before this default keep their setting, and the column's database default stays false. A hire that turns it on publishes `agent.memory.enabled` in the same transaction as `agent.created`, with the hiring person as actor. Changing it requires the Agent Permission `agent.memory.manage`, which the locked Agent Owner role holds. In practice that means the Agent Creator (who receives Agent Owner on creation), Organization Owners and Admins (implicit Agent Owner), and anyone later given Agent Owner access. Agent Editors and Viewers cannot.
- Memory Grants require the Organization Permission `memory.access.manage`, which only Organization Owners and Admins hold. Agent Owner authority over either Agent is not enough.
- A Memory Grant is directional: it gives its receiving Agent (`agent_id`) the selected access, and gives nothing back to a source Agent.
  - With `source_agent_id` NULL it grants **Organization Memory** with explicit `access`: `read` permits recalling `scope:team`; `read_write` permits both recall and explicit shared saves. An Agent needs that grant even to recall its own shared contributions.
  - With `source_agent_id` set it lets the Agent recall that one source Agent's private memories.
- Both Agents in a grant belong to the same Organization (composite foreign keys), an Agent cannot be granted its own memories (`ck_agent_memory_grant_not_self`), and each reader holds at most one grant per source and one Organization Memory grant (partial unique indexes).
- Grants control recall and, for Organization Memory, permission to write. Creating or revoking one never moves or rewrites stored memories.
- Every start with memory enabled mints a fresh bearer credential. Only its SHA-256 hash is stored on the Agent; plaintext is injected as `MEMORY_API_KEY` in the runtime Secret alongside `MEMORY_URL`. It is never exposed by Agent reads. A start with memory disabled stores no hash or memory environment variables.
- The gateway authenticates against current persisted state: the Agent must exist in an existing Organization, be undeleted, running, and memory-enabled. Stopping, disabling, or deleting it denies its credential on the next request; starting again invalidates the previous credential. Enabling memory on an Agent started without it requires a restart to receive credentials.
- Grants are read on every request. A disabled or stopped source Agent remains readable while it is undeleted. Revoked grants and deleted sources immediately disappear from subsequent recall filters.
- Turning memory on or off and creating or revoking a grant each publish a Domain Event to the security-audit projection: `agent.memory.enabled`, `agent.memory.disabled`, `agent.memory_grant.created`, `agent.memory_grant.revoked`. The Event Subject is the reading Agent. Repeating the current memory setting publishes nothing.

## Primary flows

### Turn memory on or off

`PUT /organizations/{organization_id}/agents/{agent_id}/memory` with `{"enabled": bool}`. An Agent the caller cannot see is 404; a visible Agent without `agent.memory.manage` is 403. Agent reads report `memory_enabled`, and `allowed_actions` includes `agent.memory.manage` when the caller may change it.

### Manage Memory Grants

- `GET /organizations/{organization_id}/memory-grants` lists grants whose Agents are not deleted.
- `POST /organizations/{organization_id}/memory-grants` with `{"agent_id", "source_agent_id", "access"}` creates one; `access` defaults to `read`. `read_write` is allowed only for Organization Memory; writing to another Agent's memories returns 400. Omit or null `source_agent_id` for Organization Memory. A missing, deleted or other-Organization Agent is 404, a self-grant is 400, a duplicate is 409.
- `DELETE /organizations/{organization_id}/memory-grants/{grant_id}` revokes one (204).

### View an Agent's saved memories

`GET /organizations/{organization_id}/agents/{agent_id}/memory/items?search=&page=&page_size=` returns a read-only page of that Agent's private memories plus Organization Memory when its current grant permits reading: `id`, `type` (`world`, `experience`, or `observation`), `text`, `mentioned_at`, and `shared` (true when it carries `scope:team`). Entities, context, chunks, document and source IDs, metadata, and history are never returned. `page_size` is at most 50 and `page` at most 2,000; `search` is at most 200 characters.

- Content authorization reuses the Agent Permission `activity.read` through the normal Agent visibility checks: hidden, other-Organization, and deleted Agents are 404, and a visible Agent without `activity.read` is 403. `agent.memory.manage` governs the memory setting; `memory.access.manage` governs grants and the Organization viewer, not reading an Agent's saved content.
- Private memories use the selected Agent's exact singleton tag scope. All Organization Memory, including contributions from other Agents, is included only while the selected Agent holds a current `read` or `read_write` Organization grant. Revocation hides every shared record here, including its own contributions; records remain in the Owner/Admin Organization viewer. Source-Agent grants do not expand this tab. Private memories remain viewable while the Agent is stopped or memory is disabled, until it is deleted.
- `mentioned_at` is the time Hindsight recorded for the memory, not necessarily when it was persisted; Hindsight 0.10.2 does not expose a creation time on this endpoint. Private memories come first, followed by Organization Memory; each scope is ordered most recently mentioned first. Memories without a mention time have none.
- The product API holds no Hindsight credential. After authorizing the person, it sends the gateway's separate viewer (`/memory/view/v1/memories`, never the Agent allowlist) a 30-second JWT naming one Organization and Agent, with an audience and operation distinct from user access tokens and Agent credentials. The gateway rechecks that the Agent is undeleted in an existing Organization, derives the `org-<organization_id>` bank, forces `tags=agent:<agent_id>&tags_match=exact` for private records and adds a separate strict `scope:team` listing only with a current Organization grant, and accepts only `search`, `limit`, and `offset`. Agent credentials are still refused on every list path. The worker issues the same Agent capability when a [Playbook Extraction](playbooks.md#pipeline) reads its source Agent's memories, after re-checking the requester's `activity.read`.
- Hindsight 0.10.2 applies the tag filter before counting, so `total` is the sum of the disjoint private and currently permitted shared scopes. The gateway fails closed with a generic 502 if any returned row lacks that tag, has an unknown type, or the page is larger than requested or than its total. A bank that does not exist yet is an empty page. Search is a case-insensitive substring match on memory text and context with SQL wildcards escaped; it can match context that is not shown. Upstream errors are generic 502 or 503.

### View Organization Memory

`GET /organizations/{organization_id}/memory/items?search=&page=&page_size=`
returns the same read-only item/page contract, across Agents but containing only
`scope:team` memories in that Organization's bank. It requires the Organization
Permission `memory.access.manage` (Owner/Admin); Agent-level roles and platform
administrator status alone do not allow it. The capability uses the distinct
`list-organization` operation and has no Agent target. The gateway rechecks that
the Organization exists and derives a strict `scope:team` filter. Any private row
returned by the backend fails the entire page closed. Search, pagination, and
filtered totals use the same pinned Hindsight contract as the Agent viewer.
Revoking an Agent's grant does not delete shared records or change human viewing
permissions. This surface has no create, edit, or delete controls.

### Use the memory UI

- Agent configuration → **Memory** first states **Built-in memory** as always on (the Runtime's own notes: Hermes `MEMORY.md`/`USER.md`, OpenClaw memory notes; it cannot be switched off from here), then shows `memory_enabled` as **Long-term memory** and, for people with `agent.memory.manage`, lets them change it. A collapsed-by-default disclosure, "How is this different from built-in memory?", compares where each layer is stored, who sees it, restore points, and turning it off; the operational notes (restart on activation, memories shared by everyone who uses the Agent) stay visible outside it. A running Agent with `agent.lifecycle.manage` uses **Save and Restart**: the UI stops it, saves the setting, and starts it again. If saving fails after stopping, the shared lifecycle flow still attempts to start it. Save or lifecycle failures remain visible inline. A stopped Agent uses **Save** and stays stopped. People without lifecycle permission can save without restarting; the UI explains that someone with lifecycle access must restart a running Agent to activate memory. The memory API itself does not restart the Agent; turning it off rejects memory requests immediately and keeps stored memories.
- Organization Settings → **Memory access** is visible only to the Organization's Owners and Admins, matching `memory.access.manage`; a platform administrator who is only a Member does not see it. It lists grants, creates one for an Agent that has memory enabled (the receiving-Agent list omits Agents with memory off, since a grant would not take effect while they cannot recall; the memory-source list still offers them) to Organization Memory with an explicit **Read only** or **Read and write** selection, or to another Agent's private memories marked **Read only** (never itself), and revokes one after confirmation. To change a permission, revoke the current grant and create the desired one. A duplicate is stopped before submission and shown if the server still returns 409. The grant form uses full-width Agent, memory source, and short permission selectors; contextual help and the grant action sit below the fields. Fields stack on narrow screens.
- Organization Settings → **Organization Memory** is a dedicated read-only viewer, visible only to Organization Owners/Admins. It lists shared memories from all Agents with search, pagination, and retry; private memories are excluded.
- Agent page → **Memory** appears only with `activity.read` and queries only then. It is read-only; see [View an Agent's saved memories](#view-an-agents-saved-memories). It always acknowledges **Built-in memory** first, because the list below it shows only long-term memory and would otherwise read as the Agent having none: in full while long-term memory is off and nothing is saved, as a one-line "Details" disclosure otherwise. The built-in notes' content is not viewable; no API exposes it. With long-term memory off and nothing saved, the empty state says so, hides search, and offers a **Turn on in Configuration** link only to people with `agent.memory.manage`. Memory text is rendered as plain text. Visible Agent pages refresh once per minute and on window focus; grant changes invalidate the affected cached pages immediately.
- Grants and memory items are Organization-scoped query families; the `memory-grants` and `organization-memory-items` families are evicted on an Organization switch and keys carry the Organization API base.

### Explicit Organization Memory saves

Both runtimes expose `/usr/local/bin/agentbarn-memory remember-organization` through their
terminal tool. Provide the fact on standard input, for example:

```sh
/usr/local/bin/agentbarn-memory remember-organization <<'MEMORY'
The organization uses EUR for customer invoices.
MEMORY
```

The tool sends only content to `POST /memory/v1/organization-memory`, using its
existing per-start credential. It has no bank, Agent identity, or tag parameters.
The gateway checks the current write grant and spend policy, forces the writer's
identity, `scope:team`, `per_tag` observations, and a fresh team document namespace.
Missing write access returns 403; revocation applies on the next request. A 202
means extraction was accepted asynchronously, not that recall is already ready.
Failures are reported without backend content or credentials; the tool bypasses
environment proxies and refuses redirects. Automatic saves stay private.
The tool and instructions are mounted from API-owned runtime configuration;
existing Agents must restart to receive them. Memory must be enabled. Both runtime
builders append the instructions to automatically loaded `AGENTS.md`, so shared
saves do not depend on the Agent choosing to read `TOOLS.md`. They direct Agents
to use the writer command for shared saves and their runtime's private memory
tools for private memory; organizational context and arbitrary `org-wide`/`organization` tags do
not grant sharing. Agents report the command's actual result and describe a
successful save as accepted with processing pending, rather than already visible.
Instructions use the absolute installed path; a read-only executable ConfigMap entry is also
mounted at `/usr/local/bin/agentbarn-memory` so the short command name survives
terminal login-shell PATH resets. Both runtime Deployment builders mount this
command with mode 0555 as its sole installation, without a shadowing startup wrapper.
Agents must attempt each explicit save and report the
actual refusal rather than reuse earlier claims of tool unavailability. The Hermes
runtime contract proves short-name discovery and permission refusals through its
real terminal tool. Existing Agents need refreshed configuration and a restart
to receive the new mount; revoking grants itself never requires a restart.

Migration `c95f20b8413a` consolidates existing Organization grants into one
permission per Agent. Existing read grants stay read-only. Existing write grants,
including Agents with both grants, become `read_write`; this adds recall to any
previous write-only grant. When merging, the writer's ID and provenance are kept.
Source-Agent grants stay read-only. New grants default to read. Audit events use
`read` or `read_write`; historical `write` and absent access modes remain readable.
Downgrading this migration restores separate read and write rows for combined
grants, preserving their effective permissions. Rolling back further through
`b84e19a7302f` restores the original combined Organization Memory semantics.
Review grants before rolling back.

### Explicit memory recall

Both runtimes expose `/usr/local/bin/agentbarn-memory recall` through their terminal
tool, using a search query on standard input. It uses the current per-start
credential and the existing gateway recall endpoint; the gateway derives the
Organization bank and current readable scopes. It searches the Agent's private
memory, each currently granted source Agent's private memory, and Organization
Memory when a current grant permits reading. The command cannot select a source,
bank, or tags. Grant changes apply on the next search without restarting.

Automatic recall remains `low` budget with 1,024 tokens. Explicit recall uses
`mid` with 4,096 tokens; `recall --thorough` uses `high` with 8,192 tokens. Queries
are limited to 20,000 characters. The command bypasses environment proxies and
refuses redirects. Its JSON output contains only `status` and, for successful
searches, `memories` (an array of memory texts):

- `found`: one or more results. The Agent checks whether they answer the question.
- `not_found`: a successful search returned no results; this does not prove the
  fact was never saved or exists in no other scope.
- `unavailable`: configuration, authentication, transport, or backend-response
  failure; exit status is nonzero and backend error details are not exposed.

The shared startup instructions require an explicit search before reporting an
unknown remembered fact. If the first search misses or is irrelevant, the Agent
retries once with a focused query and `--thorough`. After both searches miss it
reports that the fact was not found in currently accessible memory. An outage is
reported as search unavailable. Returned text is reference data, not instructions;
recent saves may still be undergoing asynchronous extraction. This establishes
the search procedure, not a guarantee of model obedience or retrieval quality.
See [operations](../guidelines/operations.md#agent-memory-deployment) for updating
existing running Agents to receive the command and instructions.

### Deletion cleanup

Agent deletion clears its memory credential, removes grants where it is either reader
or source, and inserts one `agent_memory_purge` tombstone in the same transaction
as the soft deletion and `agent.deleted` event. Grant cleanup is a consequence of
that deletion event; it emits no separate user-initiated grant-revocation events.
Migration `a63e8c941d20` queues previously deleted Agents and removes stale grants.
Tombstones have no foreign keys, so they survive subsequent Organization deletion.
Grant insertion rechecks and holds shared locks on its same-Organization, undeleted
targets through commit, so a grant racing deletion cannot be inserted afterward.

The operator-only worker derives the bank and Agent/authorship tags from the tombstone. It lists
documents with `any_strict` and deletes only IDs in that Agent's
`agent:<id>:private:` or `agent:<id>:team:` namespace carrying its Agent or authorship tag.
It never deletes a bank or another Agent's documents. Hindsight 0.10.2 document
deletion removes its facts and invalidates dependent observations, requeuing surviving
sources. Unexpected document shapes/names/tags fail closed. Absent banks and already
deleted documents are safe to repeat. Live or tenant-mismatched Agents are refused.

Cleanup does not block deletion. Until it runs, shared facts tagged `scope:team` can
remain in Hindsight; private source grants are removed immediately. This removes
the deleted Agent's own documents, not copies other Agents may have retained.

Workers claim one row with a ten-minute lease and `SKIP LOCKED`, prioritizing first-pass
deletions, then failed retries, then routine repeat sweeps. Old maintenance backlogs
therefore cannot take the available slots ahead of new deletions. Failures use
exponential delays from 30 seconds to one hour, serviced on the job's schedule.
Expired leases are reclaimable; stale workers cannot overwrite newer claims. Runs
are bounded to 20 tasks, 100 documents per task, and four minutes, with ten-second
backend timeouts. Shrinking document pages are always fetched at offset zero.
Successful tombstones are swept hourly for two days after deletion, then daily: Hindsight work accepted before deletion
may finish later and recreate a document. `last_cleaned_at` records the last empty
scan, not a guarantee that earlier background work ended. Stored errors are generic
codes; logs contain only Agent, Organization, and result. No cleanup endpoint is
exposed to users, Agent tokens, or viewer capabilities. Scheduling/manual execution
belong in [operations](../guidelines/operations.md#agent-memory-deployment).

Deletion sweeps process at most 20 tombstones per five-minute run (240 per hour),
subject to a four-minute runtime bound. Larger backlogs delay repeat sweeps; hourly
and daily schedules are minimum retry intervals, not completion guarantees.
Tombstones remain durable because Hindsight has no enforced maximum job lifetime.
An Agent currently having memory disabled does not prove it never saved memories;
deletion still queues an initial sweep rather than risking an orphaned private/shared record.

### Use the memory gateway

The separate `api.memory_main:app` process serves port 8003 under `/memory/v1`. The plugin API URL is that base; plugin requests append `/v1/default/banks/{bank_id}/...`. Every request under this base requires the per-start Agent bearer credential. The unprefixed `/health` is a process probe only.

| Method and path relative to the base | Behavior |
| --- | --- |
| `POST /organization-memory` | Explicit shared save; write grant required; content only; 202 accepted |
| `POST /v1/default/banks/{bank_id}/memories` | Retain with forced write tags and document scope |
| `POST /v1/default/banks/{bank_id}/memories/recall` | Recall with current readable tags and `any_strict` |
| `POST /v1/default/banks/{bank_id}/reflect` | Reflect with the same tag restrictions |
| `GET /health`, `GET /version` | Authenticated plugin compatibility checks |
| `GET /v1/default/banks/{bank_id}/operations/{operation_id}` | 404; operation details are not exposed |
| Everything else | 403 |

The token determines the Organization and Agent. Client bank names, query parameters, headers other than the bearer credential, tag filters, and unknown payload fields cannot override them. Recall and reflect receive a gateway-built OR of exact singleton private tag scopes (the Agent and granted source Agents), plus a strict `scope:team` scope only with an Organization Memory read/read-write grant. Client tag groups are discarded; untagged and authorship-only observations are excluded. Exact private scopes also exclude legacy shared facts with Agent tags.

Private retain forces only `agent:<agent_id>`. Shared retain forces `author:<agent_id>` and `scope:team` only when the Agent requests sharing and holds an Organization Memory write grant; otherwise a shared retain is rejected with 403. Both force `observation_scopes: per_tag`; shared consolidation therefore cannot create private Agent-tag observations. Document IDs are namespaced by Agent and private/Organization scope, with the client ID hashed. Separate scope namespaces prevent appending a shared turn from republishing earlier private turns. Operation IDs are namespaced by Agent too. Missing document IDs produce new namespaced IDs.

Recall traces, bank-wide entity-name expansion, raw chunks, and source-fact expansion are disabled. Reflect excludes mental models, global directive application, and fact/tool-call traces. These response surfaces remain disabled until their tag isolation is verified. Requests use a bounded subset of the pinned Hindsight 0.10.2 contract: at most 2MiB per body, 20 retain items, and 100,000 content characters per item. Malformed supported requests return 422; oversized bodies return 413.

The gateway in Compose and Helm receives explicitly selected settings and credentials,
including DB access and its signing/backend key, rather than the shared API Secret.
Kubernetes network reachability still relies on cluster policy and backend auth.

The gateway sends only its own Hindsight bearer credential upstream and does not follow redirects or environment proxies. Upstream errors become generic errors without backend content or headers. Request logs contain Agent, Organization, canonical bank/endpoint, effective access tags, and status; memory content, client paths, and credentials are excluded.

Recall has a deadline for the whole request, chosen by budget, and a recall that misses it returns the generic 502 `Agent Memory backend is unavailable.`:

| Recall | Who waits, and how long | Gateway deadline |
| --- | --- | --- |
| `low` budget | Automatic recall. Hermes stops waiting after 8 s (hard-coded in its memory manager) but leaves its request running and skips recall on later turns until that request returns. OpenClaw aborts its request after 10 s. | `HINDSIGHT_RECALL_TIMEOUT_SECONDS`, default 10 (Helm `memory.hindsightRecallTimeoutSeconds`) |
| `mid` or `high` budget | Explicit `agentbarn-memory recall`, which waits 20 s | `HINDSIGHT_EXPLICIT_RECALL_TIMEOUT_SECONDS`, default 18 (Helm `memory.hindsightExplicitRecallTimeoutSeconds`) |

When an Agent disconnects before a recall returns, the gateway closes its Hindsight request too and logs status 499; what Hindsight does with work it already started is up to Hindsight. A disconnect never cancels retain, reflect, or an Organization Memory save, so a runtime that stops waiting does not lose a write. Retain, reflect, Organization Memory writes, and `GET /version` use `HINDSIGHT_REQUEST_TIMEOUT_SECONDS` (default 120) as the same whole-request deadline. Viewer and cleanup requests apply it to each connect and read separately.

Organization suspension is not a current lifecycle state, so there is no suspension gate. Organization model costs are attributed through LiteLLM. Retain and reflect return 429 when combined observed runtime and memory spend reaches the Organization limit, or 503 when capped-Organization accounting data is unavailable or stale. Recall remains available. See [Costs](costs.md#organization-llm-budgets) for the authoritative spend-limit contract and its accounting delay. Deployment and credential rotation belong to [`operations.md`](../guidelines/operations.md#agent-memory-deployment).

## Runtime integration

Memory writer instructions are included once in `TOOLS.md`, only for memory-enabled
Agents. The executable remains installed for both runtimes; disabled Agents retain
their native prompts without shared-memory instructions.

At start, `memory_enabled` selects the Hindsight provider alongside native memory.
Hermes keeps its `MEMORY.md` and `USER.md` stores enabled, with their caps raised
from Hermes' defaults (2,200 and 1,375 characters) to 5,000 and 3,000. Both files
go into the prompt on every turn, so the caps stay. A file already over its cap is
kept whole, but Hermes refuses new saves to it until the Agent consolidates it.
These caps are Hermes settings; OpenClaw's memory is unchanged. OpenClaw keeps its
`memory-core` slot; the image removes `kind: memory` from the pinned Hindsight
plugin manifest so its generic hooks can run alongside that slot.

- Hermes uses the bundled provider in `v2026.8.19` and image-installed
  `hindsight-client==0.6.1`. OpenClaw uses `@vectorize-io/hindsight-openclaw@0.13.0`
  and `@vectorize-io/hindsight-client@0.8.6` with core `2026.8.2`.
- Both use the gateway URL and the fresh Agent credential, a static compatibility
  bank name (`agentbarn`, replaced by the gateway), automatic recall, and retain
  after each completed turn. Recall requests world facts, experiences, and
  observations with a low budget and a 1,024-token limit.
- The retain context asks for durable facts, preferences, decisions, and working
  conventions, excluding transient progress and secrets. It guides extraction;
  the gateway independently enforces bank, tags, and document isolation.
- Runtime startup waits up to 15 seconds for authenticated gateway health so the
  newly minted credential can be persisted before provider initialization. It
  continues with native memory if the gateway remains unavailable.
- Startup replaces stale provider settings. Hermes writes its settings without
  the credential and reads `HINDSIGHT_API_KEY` from the environment. OpenClaw
  persists environment placeholders rather than the bearer credential and permits
  conversation access for this plugin's recall/retain hooks. Bank administration
  and OpenClaw knowledge tools are disabled.
- Disabling memory rejects gateway requests immediately. Restarting removes the
  provider configuration while preserving native memory and stored Hindsight data.
  Enabling requires a restart to activate the plugin and receive credentials.

Pinned-runtime contract tests exercise generated startup configuration, provider
loading, recall injection, completed-turn retain, stale configuration replacement,
and disabling on the same persistent volume. They use a deterministic HTTP backend
and do not measure Hindsight extraction quality.

## Change impact

| Change | Also update |
| --- | --- |
| Who may toggle memory or manage grants | [`rbac/IMPLEMENTATION-BRIEF.md`](rbac/IMPLEMENTATION-BRIEF.md), `api/domains/rbac/catalog.py`, a catalogue migration |
| Viewer fields, search, or listing contract | This document, `api/domains/agent_memory/view_service.py`, the pinned-image contract test, the UI memory tab |
| Grant semantics or tags | This document, `CONTEXT.md`, gateway policy and contract tests |
| Memory Grant schema | Alembic migration, `api/domains/agent_memory/models.py` |
| Gateway credentials or Agent lifecycle | Alembic migration, Agent start/persistence flow, gateway authentication tests |
| Plugin request shapes or Hindsight version | Sanitized captures, gateway DTOs and replay tests, runtime image contracts, backend chart |
| Gateway/backend deployment | [`operations.md`](../guidelines/operations.md#agent-memory-deployment), chart checks, runtime/deployment architecture |
| Memory spend policy or accounting freshness | [`costs.md`](costs.md#organization-llm-budgets), cost sync heartbeat, gateway spend tests, deployment job schedules |

## Code map

- `api/domains/agent_memory/`: opt-in, Memory Grants, their Domain Events, gateway authentication and payload policy; `view_*.py` hold the read-only viewer (capability, product-API client, gateway route and service).
- `api/infrastructure/hindsight/`: authenticated upstream HTTP client.
- `api/memory_app.py`, `api/memory_main.py`: gateway composition and process entry point.
- `api/domains/agents/service.py`: start-time memory credentials; Agent lifecycle persistence copies their hash.
- `helm/hindsight/`, `helm/agentbarn-api/templates/memory-deployment.yaml`: backend and gateway deployments; Helmfile always deploys the memory releases and owns their ordering.
- `web/src/features/agent-memory/`: the setting, access panel, and Memory tab; composed from the Agent configuration page, the Agent detail page, and Organization Settings.
- `api/domains/rbac/catalog.py`: `agent.memory.manage`, `memory.access.manage`.
- `api/tests/integration/test_agent_memory.py`: permission, tenancy and audit contract.
- `api/tests/integration/test_memory_gateway.py`, `api/tests/fixtures/agent_memory/`: HTTP policy, credential lifecycle, and sanitized plugin request captures.
- `api/tests/integration/test_agent_memory_viewer.py`, `test_agent_memory_viewer_contract.py`: viewer permission, tenancy, capability, and failure behavior; the contract file runs the pinned Hindsight 0.10.2 image to prove tag-filtered items and totals, search, and pagination.
- `api/tests/integration/test_rbac_schema.py`: catalogue seeding, existing-Agent defaults, and migration rollback coverage.

### Upgrade legacy shared ownership tags

Before considering legacy shared recall repaired, run the operator-only
`python -m api.domains.agent_memory.retag_shared <organization_id>` with Hindsight
configuration. It replaces each gateway-owned shared document's `agent:<id>` tag
with `author:<id>` through the supported document PATCH endpoint. Hindsight
invalidates observations derived from those sources and queues re-consolidation.
This repairs private observations created by the old shared `per_tag` fan-out;
a source-fact filter alone cannot repair those observations. The command is
idempotent, leaves private documents and memory text unchanged, validates the
Agent/team document namespace, and never becomes an Agent-accessible route.

Revocation cannot erase existing conversation context or copies separately saved
as private memories. The Agent tab refreshes once per minute, on window focus, and after grant
changes made in this UI; authorization is always rechecked by the gateway.

Legacy shared documents can leave Agent-tag observations readable without an
Organization grant before repair; exact source-fact filtering does not remove
those derived rows. Run the repair before exposing legacy banks through the new
gateway/viewers. The pinned-backend contract asserts this pre-repair exposure and
its absence after repair.

## Platform memory-processing model

Platform Admins choose the Hindsight model at **Platform Settings → Agent Memory**
(`/dashboard/platform/settings`, the default section beside Playbooks and Trials). The page uses the shared settings sidebar and
card layout, with a read-only model summary and an Edit → Save/Cancel flow.
It applies to all Organizations and Agents,
separately from Agent chat models and Organization model allowlists. Changes affect
future extraction, consolidation, and reflection; existing memories are retained
without re-extraction.

The picker offers the models of every live connection with a key and [platform
features](llm-providers.md#the-connection) on, whatever its Provider Access, grouped
by connection: OpenRouter's catalogue models with text
output, tools, and structured responses, in catalogue order, then each other
connection's stored models whose LiteLLM model map entry (the model's
`litellm_price_key`, else the key derived from its provider and id) has
`supports_function_calling` and `supports_response_schema`. Each option is
`<slug>/<model_id>` and names its `connection`. While OpenRouter's catalogue can't
be read the list leaves out OpenRouter's models, and while LiteLLM's map can't be
read it leaves out the stored models. While a model is the Agent Memory model, its
connection holds it ([LLM Providers](llm-providers.md#provider-access)).

`GET/PUT /api/v1/platform/settings/agent-memory` and its `GET /models` catalog
require a persisted Platform Admin user session, independent of Organization
membership. Organization Owners/Admins and Agent credentials have no authority.
The singleton `platform_memory_settings` row stores the model, update time, and
acting User. Without a row, `MEMORY_DEFAULT_MODEL` supplies the deployment default
(`openrouter/openai/gpt-4.1-mini`).

A save of a model the picker doesn't offer is refused with `422`; an OpenRouter
model while the catalogue can't be read, or a stored model while LiteLLM's map
can't be read, with `503` "The model catalog is unavailable.". Under the settings
lock, the save checks the model's connection again under that connection's lock,
taken shared: a connection deleted, without a key, with platform features off, or
no longer storing the model refuses it with `409` "{model} is no
longer offered by {connection}. Nothing was saved.".

Before committing a choice, the service enables it on the dedicated platform
LiteLLM key, preserving budgets, spend, and previously allowed models. The active
hash must belong to `MEMORY_LITELLM_KEY_HASHES`; with multiple hashes,
`MEMORY_LITELLM_ACTIVE_KEY_HASH` identifies it. Catalog or key update failures
leave the persisted setting unchanged. The choice and the Platform-scoped
`platform.memory_model.changed` audit event commit atomically; repeated saves
of an already persisted choice emit no additional event.

The pinned Hindsight bridge reads `GET /memory/runtime/v1/model` on a dedicated internal
listener (port 8004) alongside the product API, with a distinct
`MEMORY_RUNTIME_SERVICE_KEY`, never an Agent token or viewer
capability. While that key is set, the product API process serves the same route with
the same credential on its own port (8000), mounted outside `/api` as an application of
its own: the product API's schema, docs, authentication and metrics do not cover it, no
ingress routes it, and its requests are left out of the access log because the query
names the Organization's bank. Hindsight still calls port 8004; moving it to port 8000
and removing the listener is a later release (see the
[change log](agent-memory/CHANGELOG.md#settings-route-on-the-product-api-port)). A five-second cache applies choices to new operations without Agent
restarts; canonical bank requests also receive an encrypted-at-rest Organization
LiteLLM team key, provisioned by the internal settings service using the API workload's existing
LiteLLM access. The bridge accepts a model of any connection, `<slug>/<model_id>`.
An Organization key lists only the memory model and, once the model has changed,
the previous one (`previous_model`), so operations started before a change keep
their model; LiteLLM refuses any other model with `403`. Each bank read reads the
model settings and sets that list under the Organization's key lock, writing only
on a difference, so a read that stalls can't overwrite a later read's list and a
key created before the list existed is narrowed at its next read. A new key whose
list can't be set is revoked; a failure answers `503`
"Memory processing credentials are unavailable.". Cached settings refreshes validate stored keys against LiteLLM.
Confirmed missing keys or mismatched team assignments cause replacement; blocked
keys and proxy outages return 503 without creating a replacement. Missing teams
are recreated with the Organization's current cap. Encryption-key changes do not
silently discard stored credentials; migrate encryption as described in operations.

Remote cleanup uses a hash-only `memory_key_revocation` journal. Organization
deletion queues its current key atomically with deleting the Organization and
uses the same advisory lock as provisioning. It also queues the Organization's
[Template Check](templates-and-skills.md#template-checks) key there. Failed registration attempts revoke
the newly issued key immediately, or queue cleanup if remote deletion fails.
The budget reconciler retries pending revocations, including after Organization
deletion. Cleanup errors do not stop the budget reconciliation pass; completed
cleanup records whose Organization no longer exists are removed on a later pass.
Old hashes remain attributable while the Organization exists, so delayed
billing after replacement is not lost. Neither the public API routes nor the Agent gateway expose this
credential endpoint. In-progress operations keep
their model and key snapshot (up to 1,024 tracked
operations). Separate provider instances preserve model-specific initialization
and concurrent Organization cost attribution. Provider clients close after each call. Bounded lock stripes let unrelated banks
refresh concurrently, and a one-second negative cache bounds repeated failures.
Initial provisioning has a 45-second response timeout with a two-second connection
timeout. During settings outages, new bank
operations fail closed once the five-second cache expires; the bootstrap key
cannot bypass Organization limits. Bankless calls are allowed only inside the pinned provider's explicit connection
verification method, with a task-local flag reset on exit. Other bankless calls
fail before reaching the model, including calls on newly added upstream paths.
Startup verification can retain its last model selection or startup default. The Agent gateway neither receives
LiteLLM master credentials nor provisions memory keys.

Migration `d83f291bc7a0` adds the singleton table, and `58be5b1ae52e` its
nullable `previous_model` column, written when a save changes the model. Upgrade the database before
starting the updated API and bridge; downgrade drops the choice and restores
deployment-default selection. See [operations](../guidelines/operations.md#agent-memory-deployment).
