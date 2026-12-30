# Agent workflows

Status: WF01 authoring and WF02 bounded execution implemented and verified locally; steps return persisted text summaries. Merge and deployment are separate delivery steps.
Source: [AF-388](https://aai-labs.atlassian.net/browse/AF-388), [AF-389](https://aai-labs.atlassian.net/browse/AF-389), [WF01 scope](https://aai-labs.atlassian.net/wiki/spaces/AF/pages/3067019322), [selected architecture](https://aai-labs.atlassian.net/wiki/spaces/AF/pages/3067248652), [unified UI](https://aai-labs.atlassian.net/wiki/spaces/AF/pages/3066101773).
Organization ownership: [AF-439](https://aai-labs.atlassian.net/browse/AF-439), [decision record](../adr/2026-11-12-organization-owned-workflows-run-by-agents.md).
Delivery sequencing: [AF-387 change log](agent-workflows/CHANGELOG.md).

## Ownership and authority

A Workflow belongs to one Organization and is not tied to an Agent. A run is one
saved Workflow Version executed by one Agent, chosen when the run starts; the
Agent is the runner of the run, not the owner of the workflow. Terms follow
[`CONTEXT.md`](../../CONTEXT.md).

**Definitions.** Every accepted Member of the Organization (`organization.read`)
reads definitions, their immutable versions and the capabilities, and creates
workflows. The creating Membership is recorded on the workflow, and every Member
who reads a definition sees its creator's name and User and Membership
identifiers, including Members without `membership.read`. Saving a version,
changing the default Agent and archiving are limited to that creator and to
Members holding the Organization Permission `workflow.manage`, which Owners and
Admins hold; any other Member receives 403. A workflow of
another Organization, or one that does not exist, returns 404. Duplicating is
creating: any Member may save a copy, which they then own.

**Default Agent.** A workflow may name one default Agent. It only preselects the
Agent when someone starts a run; it grants nobody access, and whoever starts the
run may choose another Agent. Setting it requires the author to be able to read
that Agent. Reads return `default_agent_id` only to callers who can read the
Agent, and never for a deleted Agent; everyone else sees null.

**Runs.** A run is a subordinate resource of the Agent that runs it, under the
[existing RBAC contract](rbac/IMPLEMENTATION-BRIEF.md): Organization Owner/Admin
implicit Agent authority, custom Agent Access Roles, explicit access and additive
Agent General Access all apply. Seeing a run, its history and its approvals
requires `agent.read` on the run's Agent. Starting, cancelling, deciding an
approval and re-running require `agent.update` on it. A run on an Agent the
caller cannot read returns 404, like a run that does not exist; a readable run
without `agent.update` returns 403. Run lists return only runs on Agents the
caller can read, applied before pagination and totals.

**Deleted Agents.** Deleting an Agent does not remove or archive any workflow.
Its runs stay readable under the same `agent.read` rule, evaluated against the
deleted Agent's access settings, and report `agent_archived: true`; nothing more
can be done with them (cancel, decide and re-run return 409). A run that was
still active ends as cancelled.

Every backend mutation checks current authority independently of UI controls.
Read-only Personal API Keys cannot mutate. Actor, creator and Organization
identifiers are server derived. Versions reference their definition rather than
duplicating Organization ownership, and a definition cannot move to another
Organization. Organization deletion cascades to definitions and runs; hard
deletion of an Agent cascades to its runs and clears it as a default Agent.

## Saved definitions and validation

Creation explicitly saves immutable v1. A version is the complete schema-v1
snapshot: name, outcome description, ordered step identities/names/goals,
required inputs, capability requirements and review destination. Step order is array
order. Step UUIDs and input keys must be unique. Canonical UUID-shaped step identities
use the same GUID validation in the UI and API; the manual builder assigns fresh
step identities when steps are added. A step is an Agent step (the default; stored
without a `type`) or an [Approval step](#approval-steps) (`type: "approval"`). An
Approval step follows an Agent step: it cannot be first or directly follow another
Approval step, and it carries only its name, its instructions for the person
deciding, in `goal`, and `allowed_decisions` (any of `approve`, `request_changes`,
`reject`, always including `approve`; stored in that order, and all three when
absent). Agent steps carry no `allowed_decisions`. A workflow needs 1–50 steps;
inputs are bounded to 30 with lowercase keys, text/number/boolean/file type and a
required flag. Keys start with a letter and allow lowercase letters, digits,
hyphens and underscores, up to 64 characters. The editor derives an internal key
from the label: accents fold to ASCII, text becomes lowercase, apostrophes drop,
and runs of other punctuation or whitespace become hyphens. Keys that would not
start with a letter gain an `input-` prefix (or `input` when otherwise empty).
Labels with non-ASCII letters/digits that cannot be folded, or keys exceeding 64
characters, receive a deterministic eight-digit FNV-1a suffix; the key is truncated
to fit. Blank labels remain invalid. Normalization collisions are reported on the
later input's description, from which the label derives, naming the first matching input; suffixes reduce collisions
but uniqueness is still validated rather than assumed. Keys stay hidden in both
editing and saved inspection. Existing saved keys remain unchanged until their
label is edited. Names cannot be blank. The workflow description is optional;
descriptions have bounded lengths.
Unknown fields and unsupported input/capability/destination codes are rejected.
A step's goal states what the Agent should do, including anything it should
produce. The Agent uses it to choose a useful format and publishes any generated
files as downloadable artifacts. Authors do not configure file-format switches.
The goal does not validate semantic content or promise format support; the Agent
must honestly report unmet criteria or publication failure. Authoring does not
compile or admit execution capabilities.

The separate per-step `artifact_description` field is legacy. A create or save
that still sends it has its text appended to that step's goal as
`Output: <text>` and the field stored as null; if the combined goal would exceed
4,000 characters the request is rejected with 422 naming the step. Versions saved
earlier keep their stored `artifact_description`, which is still passed to the
Agent and shown on their runs as `output_description`.
Step instructions can include success criteria. Older saved completion criteria
remain visible and are passed to the Agent; new steps do not require them.
The descriptive capability vocabulary is reasoning/business_action/native_command.
It is descriptive only: it neither enables nor restricts what a step may do when run.

A new version is an append, never an edit of an old snapshot. The definition row
is locked, its expected revision checked, the next version inserted and its
revision incremented in one PostgreSQL transaction. Competing saves of the same
revision yield one new version and one 409; neither overwrites a snapshot.
PostgreSQL also enforces unique version numbers and rejects snapshot/identity
updates or direct version deletion while its definition exists. User deletion may
null creator provenance without rewriting content. Archive increments the
revision, retains all versions and prevents further authoring. There is no
unarchive or version-delete API in WF01.

Text limits (4,000 characters for descriptions, 200 for names) count Unicode
code points on the API and in the editor; saved snapshots are read back without
input limits. Validation returns actionable 422 errors. Stale revisions and archive conflicts
return 409. The editor retains its draft after validation, transport or conflict
failure; loading the current revision is an explicit action that keeps edits
and lists what the other save changed (name, outcome, steps, inputs, final
output) before another save replaces it.

## Manual workflow building

**Create workflow** opens the manual editor directly. Users enter the workflow
name and outcome once, optionally choose a default Agent, then add steps and
inputs. Building does not save automatically; saving is explicit.
Natural-language draft generation is deferred to a separate PR by the delivery
scope update on 2026-10-15. Manual authoring has no generation endpoint, model
adapter, background completion, polling state, generation record or model configuration.

## API

Base: `/api/v1/organizations/{organization_id}`. No product workflow route is
nested under an Agent; the Agent that runs a run is a field of the run. (The
Agent-authenticated routes under [Workflows from an Agent's chat](#workflows-from-an-agents-chat)
are served by the Ingest app.) The earlier
`/agents/{agent_id}/workflow-capabilities`, `/agents/{agent_id}/workflows…` and
`/agents/{agent_id}/workflow-runs…` routes are removed.

| Route | Behavior |
| --- | --- |
| `GET /workflow-capabilities` | `authoring` (always true) and `execution`; web review only |
| `GET /workflows` | Paginated card summaries, including archives; no full snapshots. Each carries `default_agent_name` and `run_count`, both limited to Agents the caller can read. Filters: `created_by_me=true`, `archived=true\|false` |
| `POST /workflows` | `{draft, default_agent_id?, approval_notice?}`; 201 immutable v1 |
| `GET /workflows/{id}` | Latest saved snapshot, revision, archive status, creator, default Agent, [approval notice](#send-approval-requests) and current allowed actions |
| `PATCH /workflows/{id}` | `{expected_revision, default_agent_id?, approval_notice?}`; a field left out keeps its value, and a null `default_agent_id` clears it. New revision, no new version, or 409. Sending the values it already has changes nothing and keeps the revision |
| `GET /workflows/{id}/versions` | Paginated immutable snapshots, newest first |
| `POST /workflows/{id}/versions` | Full draft plus `expected_revision`; 201 new version or 409 |
| `POST /workflows/{id}/archive` | `expected_revision`; 204, versions retained |
| `POST /workflow-runs` | `{workflow_id, agent_id, version_id, client_request_id, title?, inputs}`; 202 queued run |
| `GET /workflow-runs` | Paginated runs on Agents the caller can read, newest first. Filters: `workflow_id`, `agent_id`, `awaiting_decision=true`, `status=active\|settled` |
| `GET /workflow-runs/{run_id}` | One run with step progress, approvals and current allowed actions |
| `GET /workflow-runs/{run_id}/history` | Paginated history; `newest_first=true` reverses it |
| `POST /workflow-runs/{run_id}/cancel` | `expected_revision` |
| `POST /workflow-runs/{run_id}/re-run` | `client_request_id` only; see [Run again](#run-again) |
| `POST /workflow-runs/{run_id}/approvals/{request_id}/decision` | See [Workflow approvals](#workflow-approvals-af-390) |
| `POST /workflow-runs/{run_id}/step-approvals/{approval_id}/decision` | `{decision: approve\|request_changes\|reject, note?}`; see [Approval steps](#approval-steps) |
| `GET /workflow-proposals/{proposal_id}` | One of the caller's own [Workflow Proposals](#workflow-proposals); anyone else's is 404 |
| `POST /workflow-proposals/{proposal_id}/confirm` | Creates the workflow or starts the run, with the caller's own authority; needs a signed-in session (a Personal API key is 403). 409 once replaced, cancelled or lapsed; confirming again returns the first result |
| `POST /workflow-proposals/{proposal_id}/cancel` | Cancels a pending proposal; 409 once decided |

Lists default to page size 20, maximum 100. List items retain definition metadata
and current allowed actions; their `version` contains provenance, name,
description, `step_count` and `input_count`, rather than a `draft`. PostgreSQL
projects those fields and counts directly from JSONB, avoiding full snapshot
transfer to the API or browser. Detail and version-history endpoints retain full
snapshots. DTOs use snake_case. Definition reads carry `created_by`
(`membership_id`, `user_id`, `name`; null once that Membership is removed) and
`default_agent_id`. Definition
`allowed_actions` contains `save_version` and `archive` only while unarchived and
permitted for the current actor (creator or Organization Owner/Admin); the same
authority covers changing the default Agent.

Run reads carry `agent_id`, `agent_name` and `agent_archived`, the optional
`title` (up to 200 characters) given at start, and `name`, the workflow name of
the pinned version. `status=active` selects runs that have not settled;
`status=settled` selects Succeeded, Failed, Cancelled and Rejected runs. Run behavior is
described under WF02 below.

## Workflows from an Agent's chat

An Agent can list and read workflows, propose new workflows and runs, and follow
runs for the Member it is chatting with. These routes are served by the Ingest app under
`/ingest/v1/agents/{agent_id}` and authenticated by the Agent's ingest key, like
[Agent Tasks](agent-tasks.md). The key alone is not enough: every call also needs
the `X-Agentbarn-Chat-Grant` header, a [chat grant](chat-grants.md) for the Member
whose Web Chat or Slack message the Agent is answering (a Slack user must be a
[Slack Link](slack-links.md)ed Member). Without a grant the call is 403; a wrong key
is 401. Channels with no platform User, such as Discord, get nothing.

Each call acts with that Member's own authority through the same services as the
product routes under [Ownership and authority](#ownership-and-authority), checked
again on every call: Membership, the Tier and Agent Access all
apply as they do for the Member on the web. Creating a workflow and starting a run
only propose; see [Workflow Proposals](#workflow-proposals).

| Route | Behavior |
| --- | --- |
| `GET /workflows` | The Organization's workflow summaries, as `GET /workflows` above. Unarchived only unless `archived=true` |
| `POST /workflows` | `{draft, client_request_id?}`; 202 [Workflow Proposal](#workflow-proposals). Once confirmed, the Member is the creator and the Agent being chatted with is the default Agent. A body naming any other field, such as `default_agent_id`, is 422 |
| `GET /workflows/{id}` | The latest version, with its steps and inputs, so the Agent can collect inputs |
| `POST /workflow-runs` | `{workflow_id, version_id, client_request_id, title?, inputs}`; 202 [Workflow Proposal](#workflow-proposals). Once confirmed, it always runs as the Agent being chatted with: the body names no Agent, and one that does is 422. Needs the Member's `agent.update` on that Agent, checked when proposed and again when confirmed |
| `GET /workflow-runs` | This Agent's runs the Member can read, newest first. Filters: `workflow_id`, `awaiting_decision=true`, `status=active\|settled` |
| `GET /workflow-runs/{run_id}` | One run of this Agent; a run of another Agent is 404 |
| `GET /workflow-proposals/{proposal_id}` | One of this Agent's proposals for this Member, with `page_url` and, once confirmed, `result_url` (the new workflow's or run's page); any other is 404 |
| `POST /workflow-proposals/{proposal_id}/confirmation` | Slack only: the Member's own `confirm` reply, read by Agent Barn (see [Workflow Proposals](#workflow-proposals)); 403 otherwise, 409 once replaced, cancelled or lapsed |
| `POST /workflow-runs/{run_id}/decision` | `{decision: approve\|request_changes\|reject}`. Slack only: the decision the linked Member replied at the run's waiting Approval step, read from their reply by Agent Barn (see [Decisions in Slack](#decisions-in-slack)). 409 when the run does not wait at an Approval step or several runs wait in that conversation; 403 otherwise |

Workflow reads here are the product read plus `page_path`,
`/dashboard/{organization_id}/workflows?workflow={id}`, and `page_url`, that page under the
configured `WEB_APP_URL`, for the Agent to share.

Run reads here are a smaller shape than the product read: state, reason, each
step's state and summary, the final summary and files, `awaiting_decision` and
`waiting_for` (`command_approval` or `approval_step`), `started_from_chat`, and
`run_page_path`, `/dashboard/{organization_id}/workflows?workflowRun={run_id}`, with
`run_page_url` the same page under the configured `WEB_APP_URL`.
They carry no `allowed_actions`, approval commands or inputs. The Agent never
decides on its own: there are no cancel or re-run routes, commands and Web Chat
runs are decided on the run page, and the one decision route takes only what a
linked Member replied in Slack.

A run started from a confirmed proposal records its chat origin in `workflow_run_chat_origin`, one
row per run: the Communication Connection, the location and thread the message
came from, and the chatting Member's Membership. Runs started anywhere else have
none. PostgreSQL requires the Connection to belong to the run's Agent and the
Membership to its Organization, and keeps the row unchanged afterwards; removing
the Connection or the Membership only clears that reference.

The conversation a run came from hears its news. The `workflow.chat_news` handler
of `workflow.run.changed` posts a message from the Agent into that Web Chat thread
or Slack conversation when the run starts waiting for a person (an Approval step
round, with what to check, or a command to approve) and when it ends: finished,
with the last Agent step's summary (up to 1,500 characters), rejected, failed,
blocked or cancelled. Each message carries the run page link. It is the platform's
text, not a model turn, so the Agent's own session does not see it. Nothing is
posted for starting, which the Agent already reported. Each piece of news is posted
once per run (one per Approval step round, one per command request, one per
ending), however often the event is delivered. It is posted only while the Member
who started the run still holds `agent.update` on the Agent, read through that
Membership's own scope, and while the origin Connection is still the Agent's Web
Chat or Slack Connection; otherwise the news is dropped.

- **Web Chat:** the message is stored as the thread's own Agent message, keyed by
  run and news, and an open chat is woken.
- **Slack:** the Agent's Slack app posts it with `chat.postMessage` and the
  Connection's bot token, into the thread the run came from (in a DM without a
  thread, into the DM). In a channel it starts by mentioning the Member's linked
  Slack user. Markdown bold becomes Slack's, and `&`, `<` and `>` are escaped. It
  is posted only while the Connection still has the workspace it had, the Member is
  still [linked](slack-links.md) there, and the Connection's DM and channel rules
  still allow the conversation. Slack keeps no message of ours to check against, so
  each piece of news is claimed in `workflow_run_chat_news` (unique per run and
  key) before posting; when Slack refuses the post, the claim is undone and the
  delivery fails, so its retry posts it. News of a waiting Approval step also
  carries an "Open run page" button and the replies that decide it, limited to the
  step's allowed decisions: `approve`, `changes <what to fix>`, `reject <why>`.

### Workflow Proposals

Why: [ADR](../adr/2026-12-02-chat-changes-wait-for-the-members-confirmation.md). An Agent's
`POST /workflows` and `POST /workflow-runs` make a Workflow Proposal (`workflow_proposal`) for the
chatting Member, checked up front as the product's create or start would be, and do nothing more.
Agent Barn posts it into the conversation the grant's message came from and creates the workflow or
starts the run only when that Member confirms it themselves:

- **Web Chat:** an Agent message keyed `workflow-proposal:{id}` with the proposal's page link, which
  shows as a card with **Confirm and start** (or **Confirm and create**) and **Cancel**. Only the
  signed-in viewer it was proposed for sees it; a Personal API key cannot confirm.
- **Slack:** a message in the origin thread (mentioning the linked Slack user in a channel) that
  lists the run's version and inputs or the new workflow's steps and inputs, with an "Open proposal"
  button and "Reply `confirm` here". When the Member replies, the Agent's `confirm` passes it on, and
  Agent Barn confirms only after reading the reply itself: the grant's message, as Slack returns it,
  is the Member's own, in the conversation and thread of the post, written after it, and its first
  word after any mentions is `confirm` or `confirmed`, standing alone. A Web Chat proposal cannot be
  confirmed this way.
- **Its page:** `/dashboard/{organization_id}/workflows?workflowProposal={id}`, for the Member it
  was made for, from either channel.

Confirming creates the workflow (the Agent as its default Agent) or starts the run (the proposal's
`client_request_id`, recording its [chat origin](#workflows-from-an-agents-chat)) through the same
services, with the Member's authority checked again then, and records the result and where it was
confirmed (`web` or `slack`). When creating or starting fails, the proposal is pending again until
it lapses, unless a newer proposal in the conversation came meanwhile: then it is replaced. Once the
workflow is created or the run started, the proposal stays confirmed even if recording the result
fails. Confirming twice does it once. In Slack, Agent Barn then replaces its post with the outcome and the
new workflow's or run's link.

A proposal is pending until confirmed, cancelled, replaced or lapsed. It lapses 30 minutes after it
was made; a newer proposal in the same conversation (Connection, location and thread) replaces the
pending one, so a `confirm` reply means one proposal, and Agent Barn changes the replaced one's Slack
post to say so, without asking for a `confirm`. The same Agent and `client_request_id` return
the proposal already made, whatever became of it, and a different request under that id is 409; the
command derives a create's id from the grant's message and the draft without its step ids, and a
start's as before. A proposal that Agent Barn cannot post is cancelled and the call is 503.
PostgreSQL requires the Connection to be the Agent's, the Membership to be in its Organization and
the version to be the workflow's, and keeps what was proposed unchanged afterwards.

### Decisions in Slack

Why: [ADR](../adr/2026-11-24-slack-decisions-are-read-from-the-members-reply.md). A
linked Member decides at a run's Approval step by replying in the Slack conversation
the run's news went to. The reply reaches the Agent as an ordinary message; the
Agent's `decide` passes on which decision it understood, and Agent Barn takes it
only after reading the reply itself:

- the run is this Agent's, waits at an Approval step, and was started from this
  conversation: the same Slack Connection and channel, and its thread when it was
  started in one (a run started in a DM is decided anywhere in that DM);
- no other run that the reply could decide waits at an Approval step, since a reply does
  not name its run: one started in the reply's thread, or one started outside any thread
  of that conversation (decided anywhere in it);
- the message the chat grant rests on is, as Slack returns it with the Connection's
  bot token, the linked Member's own (no `bot_id`, no `subtype`), written after the
  step started waiting;
- its first words, after any mentions, are the decision: `approve`/`approved`,
  `reject`/`rejected`, or `changes`/`change`/`request changes`, standing alone
  (`approve-ish` says nothing). The rest of the reply is the note; `changes` needs one.

The decision is then made through the same service as the run page, with the
Member's own authority and the step's allowed decisions, and recorded as theirs.
Web Chat Members, and anything else, decide on the run page.

In the pod, `/usr/local/bin/agentbarn-workflow` (`api/domains/agents/scripts/agentbarn_workflow.py`)
is the one client of these routes: `list`, `show`, `create` (a plan on standard input, with step
names, ids and input keys filled in as the editor does), `start` (inputs on standard input; the
latest version unless one is named), `proposal`/`confirm` and `runs`/`run`. Each call first asks
for a chat grant for the conversation in `AGENTBARN_SESSION_KEY`. `create` and `start` propose.
Their `client_request_id` is derived from the grant's `message_id` and the draft (without step
ids), or the workflow, version and inputs (not the title), so repeating the same request in answer
to the same message proposes it once; when the answer is lost, the command says the proposal is
unconfirmed, names its request id, and says to repeat the command with `--request-id`. All of a
call's requests stay within
120 seconds, inside the runtimes' 150-second limit for the command. The `agentbarn_workflow` tool of the Hermes and
OpenClaw `agentbarn-workflows` plugins sets that variable for the turn's conversation and runs the
command; `AGENTS.md` tells the Agent to agree on a new workflow and a run's inputs with the person
first, that `create` and `start` only propose and the person confirms themselves (on the Web Chat
card, or in Slack by replying `confirm`, which it passes on with `confirm PROPOSAL_ID`), never to
say anything was created or started until `proposal` shows it confirmed, to share workflow and run
links as they are but not repeat a proposal's, to pass on a Slack reply that decides an Approval step with
`decide RUN_ID --decision approve|changes|reject`, and to send them to `run_page_url` for any
other decision. OpenClaw names the conversation to
its tools. Hermes binds an API-server turn's tools to its run id instead, so the Communications
adapter records each run's conversation under `AGENTBARN_RUN_SESSIONS_DIR` (default
`/tmp/agentbarn-run-sessions`) while it runs; the file names the conversation and holds no
credential.

### Cards in Web Chat

Web Chat shows each workflow, run or proposal page that an Agent message links to as a card under the
message: up to three per message, and only pages of the Organization the chat belongs to, at any
host, since the Agent's links use `WEB_APP_URL`. The link stays in the text; the card is the web
app's own reading of it, through the viewer's own access, so a message cannot make a card say
anything the API does not. A run card shows the run's title, its state (or "Waiting for a
decision" at an Approval step) and its current step or why it ended; it is read again every 3
seconds while the run progresses and every 10 seconds, for up to 10 minutes, while it waits for
a person; after that it is read again when the window regains focus. Its Open button shows the run page in a dialog over the chat. A workflow card
shows the name, version and number of steps, and opens the workflow's page. A proposal card shows
what would be done (the run's version, Agent and inputs, or the new workflow's steps) with its
Confirm and Cancel buttons while it waits, read again every 10 seconds; once confirmed it becomes
the new run's or workflow's card. Each proposal has one card in a conversation, under the first of the
loaded Agent messages that links to it; later links to it stay plain links. A link the viewer cannot
read keeps no card. Messages from the person get no cards. Agent Barn's proposal message and run news always carry their page links, and Agents are told to share the workflow and run
links they get, so all show as cards, and not to repeat the link of a proposal Agent Barn posted.

## Availability

Workflows are on for every installation; there is no Platform setting to turn
them off. Migration `463f987cd60d` drops the former `platform_workflow_settings`
table and its `GET/PUT /api/v1/platform/settings/workflows` routes; its downgrade
restores the table with authoring on, because the API before it reads a missing
row as off. The Organization's Tier still decides whether new workflows can be
added or run. `platform.workflow_authoring.changed` is no longer emitted; it
stays registered so stored events and Security Audit records still resolve.

## UI and configuration

The UI described in this specification is delivered by the AF-439 UI slice
([PR #368](https://github.com/aai-labs/agent-barn/pull/368)), which follows the
API slice; the [change log](agent-workflows/CHANGELOG.md#current-state) records
the state between the two.

Workflows are managed on the Organization's Workflows page,
`/dashboard/{orgId}/workflows`, reached from the Organization navigation. It has
two tabs. **Runs** lists runs waiting on an approval, then active and
recent runs, across every Agent the viewer can read. A viewer who can read an
Agent but not update it sees its pending approvals without being able to decide
them; each row names the Agent
that runs it. **Workflows** lists the saved workflows and is where workflows are
created, edited, duplicated and archived, and where a run is started. Edit and
Archive appear only for the creator and Organization Owners/Admins; Duplicate
opens the editor filled from the saved snapshot, names the copy
"<name> (copy)" and saves a new workflow.

The Workflows tab lists workflows that are not archived, with their count;
**Show archived** switches to archived ones only (`workflowFilter=archived`). The
API's `created_by_me` filter has no control on the page. A card's name opens the saved workflow, which has
three views: Overview (the saved snapshot), Runs (that workflow's runs on Agents
the viewer can read) and Version history. A card's menu also offers Open latest
run, which opens the newest run of that workflow the viewer can see.

Starting a run opens a dialog that asks for an optional run title and the Agent
to run as, listing running Agents the viewer can update. The workflow's default
Agent is preselected when it is among them; `?agent={id}` preselects another and
takes precedence. File inputs are chosen from the selected Agent's files, so they
unlock once an Agent is chosen and clear when it changes. A started run opens on
the Organization page. The dialog and the editor's default-Agent choices both
read every Agent the viewer can see, Bots included (`include_bots=true`): each
Bot follows its Parent Agent and is named "Bot · Parent Agent".

An Agent's Workflows tab, listed under Work in the Agent's navigation panel,
shows only that Agent's runs and the approvals waiting on them, and links to the
Organization page with the Agent preselected to start a run. Workflows are not
created or edited from an Agent. The tab requires `agent.read`, independently of
conversation/activity access. An Agent that has been deleted is shown by name
with an Archived marker and no link.

A count of the approval requests the viewer may decide is shown on the Workflows item
of the Organization navigation, across every Agent the viewer can read, and on
the Workflows item of an Agent's navigation panel, for that Agent.

The navigation item appears for every Member of an Organization, and an Agent's
Workflows tab for anyone with `agent.read` on it. A failed capability refresh
keeps the last known state, so an open editor and its draft stay.

The editor is a dialog over the page. It holds the name, a description, the
default Agent (any Agent the author can see, or none), the steps and the inputs.
Default Agent choices are pills: No default, the first four Agents and the current
default when it is past them. The rest sit behind a "+N more" pill that opens a
searchable list. The Run dialog's "Run as" uses the same picker over the running
Agents the viewer can update, without a No default pill.
Each step is a card with its number, move up/down controls, a remove control and
one text box, its prompt: what the Agent should do and produce. Every step is
open at once. A step has no name field; editing the prompt sets the stored step
name to its first line, whitespace collapsed and cut at a word to 80 characters,
which run lists and the step timeline show. A step whose prompt is not edited
keeps its saved name, and the API still requires one. Each input is a card with one field, its
description, above a footer holding a Text / File / Number / Yes or no segmented
type control, a Required checkbox and a remove control. The description may run
over several lines. Editing its first line sets the stored label to that line (as
for step names) and the key from that label; editing only later lines keeps the
saved label and key. The API still stores all three. The start-run form and saved overview show
the label, and the description under it only when it says more than the label. Steps have no type selector. Opening a version saved with a legacy
step output description folds that text into the step's text, as the API does on
save; no new version is written unless the author changes the plan. A change to
the default Agent alone saves no version.
The editor supports adding, removing and reordering steps. Removing a step with a
prompt asks first in the shared confirmation dialog; an empty step is removed at
once. There is no undo. Removing the last step offers an empty state and disables
saving. The step whose prompt or controls have focus shows its number in the
accent colour. Saved overview and
version history expose actual snapshots; a version saved with a legacy step
output description still shows it. Closing a changed draft, removing a step and
archiving use the shared branded dialog. Run is disabled while execution admission is unavailable
and for an archived workflow. Drafts are saved with Web review as their
destination; the editor offers no other.

The workflow list uses individual cards with the saved version, archive status,
description, the default Agent (name and avatar, or Unassigned) and a run count.
The default Agent is shown only when the viewer can read it, and the count covers
only runs on Agents the viewer can read, as the run lists do, so a card reveals no
activity on other Agents. Counts for a page of cards come from one grouped query
on the run table's workflow index. Run reads **Assign & run** when there is no
default Agent. A card's name opens the saved definition and the grid adapts to
narrow screens.

The saved Overview shows numbered steps beside one focused detail panel.
Overview, Runs and Version history are compact tabs; archive and duplicate live
in the workflow actions menu. A historical snapshot identifies its version and
offers a return to the latest version; running from it starts that version, and
editing always starts from the latest snapshot. Numbered steps describe plan
order, never execution status. Save validation names one-based steps/inputs and
the visible field labels, scrolls to the first invalid field and links each error
to its field. Fields also show accessible inline feedback after blur, and all
invalid fields are revealed after a save attempt; editing revalidates revealed
fields without submitting. Both client and API validation retain the draft;
client validation prevents submission of an invalid draft. If save authority disappears, the form is disabled and
keeps the retained edits visible.

Definition query keys include Organization identity, with structured
prefixes for each definition and its history; run queries add the Agent only as a
filter. List/history components fetch only
while their view is mounted; the history is not prefetched by selecting a
workflow. Definition reads have a 30-second freshness window, no polling and no
focus-based refetch. Within that window a returned view can reuse a cached read; a remounted
stale view refetches. Cached permission affordances can consequently lag a grant
change until a new request, but backend authorization remains decisive on every
request. Observed access errors replace protected views.

Successful saves seed the exact detail cache from the server response, avoiding
an immediate redundant detail GET, and invalidate the scoped lists/history.
Archive invalidates the definition and history as well as its scoped lists.
Mutation 403/404/409 responses also invalidate the affected definition,
capabilities and lists, so the server's current `allowed_actions` decide whether
authoring controls stay enabled. Organization switching evicts workflow caches, while
page state is keyed by Organization so drafts cannot cross scope.

The Organization page keeps its position in URL parameters: `workflowsTab`
(Runs or Workflows), `workflow` (the open saved workflow), `workflowView` (its
Overview, Runs or Version history), `workflowRun` (the open run),
`workflowFilter`, `workflowPage` (list), `workflowRunPage` (recent runs) and
`workflowVersionPage` (history), plus `agent` for the Agent to preselect when
starting a run. Reloads and returning from a definition retain list and history
positions. Invalid, nonpositive or unsafe-integer page values fall back to page
one. Page-one parameters are omitted, and an out-of-range result offers a return
to the first page. Version page position is reset when opening a different
definition. An Agent's Workflows tab uses `workflowRun` and `workflowRunPage`.
The earlier `/dashboard/{orgId}/agents/{id}/workflows` links still resolve: one
naming a saved workflow and no run opens that workflow on the Organization page,
and any other opens the Agent's Workflows tab, keeping the run it names.
Leaving the Workflows page discards its unsaved local draft; save or discard
changes before navigating away.

See [operations](../guidelines/operations.md#workflow-authoring-wf01) for
migration and rollback guidance.

## Change impact and deferred slices

Implementation lives in `api/domains/workflows/` and
`web/src/features/workflows/`.
Approval notices live in `api/domains/workflows/approval_notices.py` and
`approval_notice_repository.py`, with the Slack calls behind
`api/domains/communications/slack_messaging.py`.
Schema migrations: `a38801c6e001` after `c42e91b7a603` creates authoring records;
`a38802d7f002` adds the Platform authoring setting, which `463f987cd60d` removes. Merge revision `c32e42bb0396`
joins it with staging head `d72b85f19c40`. Execution revision `a38901e8a003`
and current staging head `a4e9c2d7b615` join at no-op merge `f8740a67b788`. Changes to snapshots must
move DTO validation, migration where needed, UI Zod schemas, tests and this
specification together. Execution pins an immutable saved version and validates
actual run inputs; what a step may do is governed by the configuration of the
Agent chosen for the run. Migration `e4b439a1c7d2` moves ownership to the
Organization; see [Organization ownership migration](#organization-ownership-migration-af-439).
Migration `8f8ee3274532` after `b7e2c41d9a63` adds `workflow_run_chat_origin`
([Workflows from an Agent's chat](#workflows-from-an-agents-chat)); its downgrade
drops the table and keeps the runs.

Command approvals are delivered by [Workflow approvals](#workflow-approvals-af-390),
and a Slack direct message about them, and about Approval steps, by [Send approval requests](#send-approval-requests);
other notifications, provider adapters and fanout belong to later AF-387 slices. No release version bump accompanies WF02.

## WF02 execution and outputs

WF02 runs each step as a new session in the Agent chosen for the run (a step continued after a
late [approval decision](#workflow-approvals-af-390) resumes its own session) and persists text results
in PostgreSQL. Every step of one run uses that same Agent. A step is governed by whatever is configured on the Agent: its
tools, connected Integrations, approval mode and spend limits. A step can do
exactly what the Agent can do in chat, under the same rules, including acting
unattended wherever the Agent may act unattended in chat. [Agent artifacts](agent-artifacts.md)
adds optional shared chat/workflow files with private Garage/S3 bytes, scoped
publication, immutable ID/checksum handoff, attachments and retention. Each
step's goal guides the requested output (a legacy `artifact_description` on an
earlier version is still passed along); text-only results remain supported
without storage. Every completed step
reports its actual result in its summary, bounded to 4,000 characters, including
facts later steps need. Summaries are requested as readable Markdown without expiring artifact download links; users download published files from the attachments. The last step's summary also serves as the final result.

A Member explicitly reviews
a saved version's typed inputs, chooses the Agent to run as and starts it, which
requires `agent.update` on that Agent. The Agent must be running. A run
pins its Agent, version, initiator User/Membership, inputs and the Agent's runtime kind; none of them can change afterwards. It
does not pin a runtime image or model, because the Agent's current configuration
applies. Historical saved versions are addressable directly. Start identities are
unique per definition; identical retries return the original run, including after
archive, while a changed Agent, actor, version, title or inputs return 409. Reusing
an identity against a different Agent is therefore a conflict, never a second run
and never a view of a run on an Agent the caller may not read. Starts serialize per Agent and per workflow for transactional consistency, so concurrent starts of one workflow on different Agents queue behind each other.
Workflow admission does not impose an active-run concurrency cap; multiple runs
can execute as separate sessions in the same Agent.
Declared step capabilities do not gate admission. All run reads use current visibility of the run's Agent before
totals/pagination; start/re-run/cancel require `agent.update` on it, including custom and
general Agent Access. Read-only keys cannot mutate. Viewers can inspect run
progress, summaries and history. Run detail defaults to the overall run view,
labelled Result ready after success and Run overview otherwise. The navigation card
uses an icon, descriptive subtitle and chevron, with an accent background when selected.
Successful runs retain the completion banner above the Agent's final summary. Selecting a step
in the numbered rail replaces the main panel with that step’s persisted Markdown
result, or its current waiting/in-progress/no-result state. The overall-view
control stays visible so users can return to the final summary. Selection stays
within the current run; changing runs resets to the overall view. Results use the
shared chat Markdown viewer. A compact Time taken card shows durations. Each completed step shows
wall-clock time from its first attempt admission to its persisted checkpoint,
including dispatch waiting and any attempts recorded by older versions. The API exposes nullable `started_at` and
`completed_at` fields derived from existing attempts/checkpoints; no migration is
needed. Unfinished steps show their status, and missing timestamps are unavailable
rather than zero. Total run time spans run creation through settlement and includes
queueing and any earlier attempts. Selecting a completed step also shows its duration. The
run screen also lists the run's history newest first as Activity (one `history?newest_first=true` read,
refreshed when the run's revision changes), so a failed attempt's
reason stays visible after an attempt ends; a completed step shows only
"Step completed" there, since its summary belongs to the step. While a step runs, the
single-run read includes `attempt` (number, start, deadline and
`server_time` (the API's clock, which the screen uses for elapsed and remaining time so a
skewed browser clock cannot distort them) and `agent_unresponsive`, true when the Agent has
not accepted the step after 60 seconds). The
rail and overview show the attempt and a live elapsed/timeout clock; an unresponsive Agent
shows a warning pointing to the Agent page to restart it. No migration is needed. Step-rail connectors join the centers and edges of adjacent markers. Run detail uses one breadcrumb row, "Workflows / Run detail"; the workflow's name
is in the run header. Its Workflows control clears the selected run and returns to
the Runs tab of the Workflows page. Overview, Runs and Version history use `workflowView=overview|runs|history`
as their source of truth; an absent or invalid view falls back to Overview. Tab
changes and opening/closing runs add browser-history entries without scrolling.
Run-list pagination uses `workflowRunPage`; returning from a run retains that page.
Reloads, direct links and browser back/forward preserve the selected view and
workflow. The legacy workflow URL redirects preserve these parameters. The focused
workflow layout stays consistent across its overview, list, history and run detail
so returning to Runs does not reintroduce the surrounding Agent header.


### Run again

`POST /workflow-runs/{id}/re-run` takes only a `client_request_id` (a body with
anything else is rejected with 422) and returns 202 with a new run. The server
copies the original run's pinned version and inputs, so a caller cannot change
either; the run's own version is used even when a newer one has been saved. It
runs on the same Agent as the original and keeps its title. It
follows the start path: `agent.update` on that Agent, a running Agent, a non-archived workflow
and the same admission, ledger and wakeup. A run whose Agent was deleted cannot be
repeated (409); start a new run and choose an Agent instead. Only a settled run (Completed, Failed
or Cancelled) can be repeated (409 otherwise), and not one whose inputs retention
has already removed (409). The original run, its history and its revision are not
touched.

The new run is a separate run with its own history. `workflow_run.rerun_of_run_id`
(nullable, self-referencing, `ON DELETE SET NULL`) records the original, exposed as
`rerun_of_run_id`; its first history entry has kind `RERUN_STARTED` and reads
"Re-run of run 12345678 using version N", where the id is the original's first
eight characters. The initiating User is whoever requests the re-run. A request
identity is unique per definition as for starts, and for a re-run it is bound to the
original run and the actor rather than to inputs: a retry with the same identity and
original returns the same run, even after retention has removed the original's inputs;
reusing it for another run or by another actor returns 409. The server advertises `rerun` in `allowed_actions` for a settled run
whose inputs remain, while its Agent is running and its workflow is not archived. A
BLOCKED or PAUSED run is still live and has no re-run; cancel it first.

In the UI, settled runs with `rerun` in `allowed_actions` show **Run again** in the
header when the overview's Run workflow would also be enabled (execution enabled and
available, and `agent.update`). It asks for confirmation, keeps one request identity
across retries from that run page, then opens the new run. A re-run shows "Re-run of
run …" linking to the original, and the Runs list marks it "Re-run".

The PostgreSQL ledger comprises `workflow_run`, `workflow_attempt`,
`workflow_checkpoint`, `workflow_history` and `workflow_approval_request`. Each transition stages a safe
`workflow.run.changed` Domain Event in the same transaction. After commit, the
service or controller immediately enqueues the staged delivery IDs; a broker
outage leaves durable pending deliveries for recovery. Its handler advances
the run and sends a newly admitted step to the Agent's private trigger server
(`POST /agent-triggers/v1/workflow-steps` on port 8082, authenticated with the
Agent's trigger key). The scheduled pass recovers missed wakeups once per minute, rotating bounded active and parked scans separately so parked runs cannot starve active runs and lifecycle/authority changes are still audited.
Each attempt is sent at most once: `dispatched_at` records the Agent's acceptance,
and the trigger server commits an attempt receipt in its existing PVC-backed SQLite
journal before file I/O or runtime execution. The same attempt is refused even
after callback loss or process restart. A crash after receipt commit can leave
unexecuted work blocked; it does not authorize replay. Receipts contain only
attempt UUIDs and remain with the Agent volume. Each
completed step checkpoints its summary and step identity. Subsequent attempts
receive those summaries and the pinned inputs within a bounded context packet;
completed steps are never replayed to reconstruct context. Oversized context is
rejected rather than silently truncated.

The trigger server starts a new runtime session (`workflow-<attempt id>`): Hermes
through `/v1/runs` with its event stream, OpenClaw through
`/v1/chat/completions`. The Agent replies with a JSON summary; plain prose is
accepted as the summary. A step whose reply is a [model proxy notice](../architecture/runtime-and-deployment.md#model-proxy-notices), such as a spent limit, fails with that notice as the reason. Malformed result envelopes receive one correction turn in the same session, instructing the Agent not to repeat work or use tools. If correction fails, the attempt reports a non-retryable failure rather than recording malformed output as successful prose. Machine routes at `/workflow-runtime/v1/attempts/{id}`
(`handoff`, `result`, `failure`) are outside the product API and public discovery.
A derived capability binds one attempt/generation. Handoff and outcome admission
check current initiator authority, Agent lifecycle, generation, attempt state and
deadline under the run lock. An explicit non-retryable failure fails and settles the run; a retryable failure blocks it for inspection.
An attempt exceeding its 15-minute deadline is fenced, a stop is requested and
the run blocks with an uncertain-outcome reason. No unfinished step is automatically
replayed: session end, callback loss and stop acknowledgement do not prove absence
of external effects. Inspect effects before explicitly starting another run;
there is no generic resume/reconciliation API in this slice. Command approvals follow
[Workflow approvals](#workflow-approvals-af-390). Agent stop or lost initiator authority pauses
progression; restarting the Agent does not resume it implicitly.

The result envelope accepts only `summary` and `criteria_met: true`. It does not
accept file payloads. Files use the shared artifact publication protocol before
completion; the checkpoint includes exact IDs/checksums of READY files from that
attempt. A completed result commits the checkpoint, progression and Domain Event
atomically. Exact duplicate results are acknowledged without
replaying progression; changed or stale results are rejected.

Cancellation records CANCELLING before stopping. New handoff/result admission fails
immediately; the trigger server is asked to stop the session (best effort: it stops
a Hermes run, or closes an OpenClaw turn's connection, on which OpenClaw stops the turn
and its running command) and CANCELLED is recorded. Work the session already performed
is not undone. Completed summaries remain
available. Deleting an Agent fences and stops its attempts and cancels its active
runs; the runs remain readable as described under
[Ownership and authority](#ownership-and-authority). Hard Agent deletion cascades
that Agent's runs, and Organization deletion cascades definitions and runs. Active runs
retain their checkpoint summaries. Settled inputs, checkpoints, content-bearing
history, approval commands and guidance, and notes at Approval steps (including the
note quoted in a rejected run's reason) expire after the module-owned 90-day
retention period, while run status and metadata (including who decided each
approval, and when) remain. File retention and purge are independent and follow the
[shared artifact lifecycle](agent-artifacts.md#retention-deletion-and-recovery).

The run routes are listed under [API](#api). Collections retain the
standard 20/100 pagination bounds. Server-derived `allowed_actions` (`cancel`, `rerun`, `decide`) controls
those actions with independent backend authorization. Artifact routes and generic
resume are not exposed.

The Workflows UI includes explicit input review, a Runs view, durable step
progress/history and cancellation confirmation. `workflowRun` retains the run in
the URL. Queries include Organization identity, refetch on focus, poll
queued/running/cancelling mounted views every three seconds and stop on parked
(paused/blocked/awaiting approval), terminal, error or unmounted views. Focus refetch and mutations
still refresh parked views. The Runs tab's Active list is paged 50 at a time. The
approvals inbox and the navigation badge read one page of 100 runs awaiting a
decision, so the badge counts at most 100. Starting or re-running a run also
refreshes the workflow list, whose cards carry run counts. A run whose Agent was
deleted names its files without download controls, because that Agent's files
are gone. Run again is hidden when the Tier leaves out workflows. Start retries retain their identity and inputs. Access errors replace
protected run content. Authoring retains its existing cache behavior.

Run screens use the agreed Workflow Playbook layout: a start-run dialog, a
full-page run view, a breadcrumb, run header with status badge, a Steps rail, summaries, run activity
and Keep running/Cancel run confirmation. The shell owns the page frame and section navigation. The Agent mobile header
and section title remain mounted but hidden while a run or its start screen is open. Run detail returns
each completed step's `summary`, shown under “What each step did”, and a
`final_summary` once succeeded, shown with the chat Markdown viewer on the
completion card. The last step is excluded from the per-step card on success to
avoid repeating its text. Run and selected-step file attachments are delivered
through the shared [Agent artifact service](agent-artifacts.md) alongside summaries.
Dedicated preview pages remain a follow-up; command approvals and Approval steps can
also reach one person in Slack ([Send approval requests](#send-approval-requests)).

## Workflow approvals (AF-390)

Terms follow [`CONTEXT.md`](../../CONTEXT.md): **Workflow Approval Request**,
**Approval Decision** and **Awaiting Approval**. Approvals extend the Agent's own
command approval; they never widen what its approval mode allows.

- **Coverage.** Both runtimes. A command the Agent's policy does not flag (approval mode
  `off`, or `auto` judging it safe) runs unattended. An OpenClaw Agent in `manual` asks
  about every command. The bullets below describe Hermes; [OpenClaw steps](#openclaw-steps)
  says what differs.
- **Live window.** On `approval.request` the trigger server reports the verbatim
  command to `POST /workflow-runtime/v1/attempts/{id}/approvals` and polls
  `GET …/approvals/{request_id}`. Only a verbatim `command` of at most 100,000
  characters is put to a person; anything else stops the step as needing attention.
  The API persists the request (run, step, attempt, session, Hermes run ID, command
  and its SHA-256) before review is exposed and keeps it decidable for
  `APPROVAL_LIVE_SECONDS` (270) counted from when Hermes raised it (`age_seconds`,
  from the event timestamp), ending before Hermes's 300-second auto-deny. A retried
  report of the same Hermes run and command returns the same request in whatever
  state it reached, with only the seconds left. The attempt deadline extends by the
  window; a live decision gives back the part not waited, so only time spent waiting
  for a person is added to the step's budget. Decide is offered only while the window
  is open. Approve is sent to Hermes as `once` and confirmed with `…/released`;
  `session` and `always` are never offered. Hermes's approval endpoint takes no request
  identifier, so `once` answers the run's active approval. Decline sends Hermes `deny`,
  stops the run, and only once both succeed resumes the same session
  (`resume_session`) with the decline and verbatim guidance.
- **Parking.** When the window closes the trigger server calls `…/park` before
  stopping the session. Park and decision serialize under the run lock: a decision
  that arrived first wins and is acted on; otherwise the request becomes `PARKED`, the
  attempt `STOPPED` and the run `AWAITING_APPROVAL`. Parked runs keep their file pins,
  never expire and can be cancelled.
- **Late decisions.** Approving or declining a parked request queues a new attempt
  that resumes the request's original session with a continuation prompt naming the
  command and decision (and guidance). A late approval never releases the command:
  if Hermes flags it again, a new live request is raised. Every resume sends
  `resume_require_history`; Hermes refuses a session with no stored history, and the
  attempt fails instead of continuing blind.
- **Bounds.** The third decline in one step blocks the run (cancel only) and fences
  the session.
- **Authority.** Deciding requires current `agent.update` on the run's Agent, checked at
  decision time; the decider is recorded. Runtime callbacks cannot record a decision:
  the attempt capability reaches only raise, status, park and released
  (`/workflow-runtime/v1/attempts/{id}/approvals…`), and released is refused (409)
  unless a person already approved the request. Only the product route
  `POST /workflow-runs/{run_id}/approvals/{request_id}/decision`, with a signed-in
  person's `agent.update`, decides. A late decision continues only while the Agent runs,
  the initiator keeps authority and the decider still holds `agent.update`; until then
  the run stays Awaiting Approval with the decision recorded. If the decider lost
  access, the request returns to `PARKED` for someone else to decide. Agent stops,
  managed updates and authority changes never lapse a parked request. Initiator
  authority loss or an Agent stop while a request is live pauses the run and lapses
  it; cancellation, a reported failure and settlement lapse open requests in the same
  transaction, so a stopped run never waits in the inbox. A decided, lapsed or stale
  request returns 409.
- **Interruption.** An attempt that expires (restart, lost session) blocks the run as
  uncertain and lapses its open request, like any expired attempt: Hermes may have
  denied the command itself and carried on, so an ended session is no evidence that
  nothing ran.
- **Reads.** Single-run reads carry the current step's latest request (`approval`) and
  every request of the run (`approvals`). List reads carry `approval` only while it
  awaits a decision; `awaiting_decision=true` lists only those runs.
- **UI.** A request awaiting a decision leads the run page: an amber approval card
  with the exact command, a live countdown or the paused explanation, optional
  guidance, and Approve/Decline when `allowed_actions` includes `decide`. The card
  states that this is everything the runtime reports about the command. The run badge reads
  "Waiting on you" (live) or "Awaiting approval · paused" and the step's rail marker
  turns amber. Decided commands stay on their step: rail chips count approvals and
  declines, and step detail lists each command, its outcome, decider and guidance.
  The Workflows navigation item shows the count of requests the viewer may decide,
  polled every 10 seconds; Viewers see the inbox as "Waiting on approval".
- **Inbox.** The Organization Workflows page's **Runs** tab leads with the runs
  waiting on approval across the Agents the viewer can read; an Agent's Workflows
  tab shows the same for that Agent alone. See [UI and configuration](#ui-and-configuration).

### OpenClaw steps

OpenClaw raises no approval events. Its `agentbarn-approvals` plugin holds the command and
asks the step's own trigger server, `POST /agent-triggers/v1/workflow-steps/approvals`, with
the runtime key the two share inside the pod. The trigger server matches the session to a
step it is running, else answers 404 and the command is refused. It then uses the same
requests, live window, parking and decisions as for Hermes. The differences:

- The request holds the whole command, followed by its folder, variable names, node and
  elevated rights when set. Invisible and text-direction characters appear as codes such as
  `\u{202e}`. A command over 100,000 characters is refused.
- A step asks about one command at a time; a second one waits for the first decision.
  The window counts from when the plugin first held a command of that model reply.
- Approve lets that one command run. Decline and parking close the turn's connection, on
  which OpenClaw stops the turn. After a decline the same session continues with the guidance.
- When one model reply holds several commands, OpenClaw starts them only after each has been
  decided. A decline or parking therefore also stops the ones approved before it, which the run
  page still shows as approved. The continuation prompt, on both runtimes, tells the Agent that
  other commands of that reply may not have run.
- Before continuing a session, the trigger server reads its history from OpenClaw
  (`GET /sessions/{key}/history`) and fails the step when there is none, because OpenClaw
  would start an unknown session afresh.
- Time spent waiting for a person does not count towards the turn's 15 minutes.
- Sub-agents a step starts cannot ask. The decision model decides about their commands, and
  one it does not allow is refused.

Migration `d1a390e7b2c4` adds `workflow_approval_request`, a partial index on open
(`LIVE`/`PARKED`) requests and the `AWAITING_APPROVAL` run state; downgrade blocks
parked runs. Agents need the updated trigger server (Agent update/restart) for live
approvals; older trigger servers keep the previous stop-and-block behavior. Refusing
an empty resumed session needs the updated Hermes base image; older images ignore
`resume_require_history`.

## Send approval requests

Terms follow [`CONTEXT.md`](../../CONTEXT.md): **Approval Notice**. A workflow can
send a Slack direct message whenever one of its steps raises a
[Workflow Approval Request](#workflow-approvals-af-390) and whenever a run opens a
round at one of its [Approval steps](#approval-steps). It goes to one chosen Slack
user, or to whoever started the run. Slack only tells them; the decision is made on
the web, which checks their access when they decide.

- **Slack app.** The messages are direct messages from the Agent's Slack app, which
  Slack refuses with `messages_tab_disabled` (recorded as `FAILED`, see Failures)
  unless the app's **App Home → Messages Tab** is on. The
  [generated manifest](agents.md#invariants) turns it on; an app made from an older manifest
  needs it turned on under the Slack app's settings.
- **Setting.** `approval_notice` on the workflow, outside its versions: `enabled`
  (off by default), `platform` (`slack` only), `recipient` (`slack_user`, the default,
  or `run_initiator`), `slack_user_id`, `slack_user_name` (the name when chosen) and
  `slack_team_id` (the workspace the user was chosen from). One switch covers both
  command requests and Approval steps. Turning it on for `slack_user` without a user
  is refused (422); the database refuses it too. With `run_initiator` no user is
  needed; a user already chosen is kept but not used. It is
  changed with the default Agent's authority (creator or `workflow.manage`), through
  `PATCH /workflows/{id}` or on create. Reads return `recipient` and the user fields
  only to those who may change the workflow; everyone else sees only whether it is on.
- **Choosing the user.** `GET /organizations/{organization_id}/slack-workspaces`
  lists the Slack workspaces reached by an enabled Slack Connection of an Agent the
  caller holds `agent.update` on, each with those Connections. The editor searches
  people through one of them with the Connection's existing directory route
  (`…/connections/{connection_id}/directory/users`, which needs that same
  `agent.update`); with more than one workspace the author picks the workspace first.
  Saving a newly chosen user repeats the check on the server: the workspace must be
  one the author reaches that way and the user an active, human member of it, or the
  save is refused (400); the stored name is the one Slack reports. Keeping an
  already-saved user in the same workspace is not re-checked. The person chosen needs no Slack link and is
  not matched by email.
- **The run's initiator.** With `run_initiator` the message goes to the run's
  initiating Membership (whoever started it, or requested the re-run) as their active
  [Slack Link](slack-links.md) in the workspace of the run's own Agent's Slack
  Connection. They are never found by email. Without a link there, or when the
  Membership is gone, nothing is sent (`no_slack_link`, `no_initiator`) and the request
  waits on the web. The link is looked up when the message is posted, so a link made
  after the request was raised still counts. A run started in a Slack thread also gets
  that thread's [run news](#workflows-from-an-agents-chat); both are sent.
- **Who is told.** When a request is raised or an Approval step round opens, the API
  notes the workflow's current recipient beside it (`workflow_approval_notice`, with
  either `request_id` or `step_approval_id`), in the same transaction and without
  calling Slack; the runtime's response stays `{id, live_seconds}`. A handler of its
  own on `workflow.run.changed` (`workflow.approval_notice`) then posts the message
  only if the run's own Agent has an enabled Slack Connection whose workspace (Slack
  `auth.test`, cached for ten minutes) is the stored one, or for `run_initiator` the
  one the link is looked up in. Otherwise nothing is sent and the request stays on
  the web; another Agent's Slack in that workspace is never used. Changing or turning
  off the setting later does not redirect a request or round already open. Each
  round at an Approval step (after Request changes, the next one) sends its own
  message.
- **The message.** For a command: a title, the Agent, the step number and the
  workflow's name, the time left while live (Slack shows the deadline in the reader's
  time zone; a message first posted after it says the step is paused), and one link button, **Review and approve**. For an Approval step: a
  title, the Agent, the workflow, the step number and name, and **Review and decide**;
  never the step's instructions or the results under review. Both link to
  `{WEB_APP_URL}/dashboard/{organization_id}/workflows?workflowRun={run_id}`. The link
  is a plain URL with no token; opening it needs a signed-in session and never
  decides. The message never contains the command or guidance.
- **Keeping it current.** The handler updates the message as the request moves on:
  `PARKED` keeps the button and says the step is paused, waiting for a decision; the
  button goes away on `APPROVED` (and `RELEASED`, which follows it), `DECLINED` and
  `LAPSED`. An Approval step message keeps its button while `WAITING` and settles on
  `APPROVED`, `CHANGES_REQUESTED`, `REJECTED` and `LAPSED`. A request or round that
  settled before the message was posted is not posted. The
  Slack channel and message timestamp are stored with the notice, and later updates
  use the same Connection's bot. Work on one notice is serialized with a
  transaction-level advisory lock, never a lock on the request, so a decision on the
  web never waits for Slack.
- **Failures.** The handler has its own Event Delivery, so a slow, failing or
  unreachable Slack never touches the step, the run or a decision. Slack being
  unreachable or rate limiting is retried by the outbox; a Slack refusal (for example
  `user_not_found`) is recorded on the notice as `FAILED` with its code and not
  retried. The runtime never learns whom to message.
- **Opening the link.** The run page shows the approval card with the command and
  Approve and Decline to those with `agent.update`. Someone who can read the Agent
  but not update it sees the request and a refusal naming `agent.update`; someone who
  cannot read it sees that the run runs on an Agent they cannot access, rather than
  an empty page.

Migration `cb14de9a231b` adds the workflow's `approval_notice_*` columns, off for
every existing workflow, and `workflow_approval_notice`. Its downgrade drops both;
messages already posted stay in Slack unchanged. Migration `e4b7c2a91d53` (after
`7d1e5a9c3b20`) adds `approval_notice_recipient` (`slack_user` for every existing
workflow) and lets a notice point at an Approval step round or name the run's
initiator. Its downgrade deletes those notices and turns off workflows that send to
the run's initiator without a chosen user. No Agent update or restart is needed.

## Approval steps

An Approval step stops the run until a person decides on the result of the Agent
step before it. Terms follow [`CONTEXT.md`](../../CONTEXT.md): **Approval Step**
and **Step Approval**.

- **Waiting.** When the step before it completes, the run opens round 1 of a Step
  Approval and moves to `AWAITING_APPROVAL` with the reason "Waiting for approval at
  step N: name"; the Approval step reads as `WAITING`. Nothing is sent to the Agent.
  The run waits without a deadline: Agent stops, managed updates and authority
  changes do not end it. Cancelling, deleting the Agent or any other settlement
  lapses the round. `awaiting_decision=true`, the approvals inbox and the badge
  include runs waiting at an Approval step.
- **Deciding.** `POST …/step-approvals/{approval_id}/decision` requires current
  `agent.update` on the run's Agent, as for command approvals, and accepts only the
  step's allowed decisions (422 otherwise); read-only keys cannot
  decide and a deleted Agent's run returns 409. Concurrent decisions serialize under
  the run lock: the first wins and later ones, or a decision on an earlier round,
  return 409. The decider, time, outcome and note are recorded per round.
  - **Approve** (optional note) moves to the next step, or completes the run when the
    Approval step is last. Later steps receive "A person approved the previous
    step's result" and the note among the completed steps.
  - **Request changes** (note required) runs the step before again in a fresh
    session and then opens the next round. That step's earlier result stays as a
    superseded round; later steps and the run's result use only its current round.
    The new attempt's packet carries `revision_request` (`notes` and
    `previous_result`, including its files), and its instructions say that actions
    taken outside the workspace last time already happened. This is the one case
    in which a completed step runs again, and only on a person's request. There is
    no limit on rounds.
  - **Reject** (optional note) settles the run as `REJECTED` with the reason
    "Rejected at step N: note". A rejected run can be run again like other settled
    runs.
- **Reads.** Steps carry `type` and `round` (the current round; above 1 after
  changes were requested), an Approval step its `instructions` and
  `allowed_decisions`, and an Agent step
  that ran again its superseded results in `earlier_rounds`. Runs carry
  `step_approval`, the round awaiting a decision, and the single-run read every
  round in `step_approvals`. While a round
  waits, `allowed_actions` is `decide_step` and `cancel` for those with
  `agent.update`. A run whose last step is an Approval step reports the result of
  the Agent step before it.
- **Retention.** Notes are content and expire with the run's other content; the
  outcome, decider and time remain.
- **UI.** Below the steps, "Add step:" offers **Agent** and **Approval**; an Approval
  step is a dashed amber card asking what the person deciding should check, with
  **Allowed decisions** chips (Approve is always on), and Approval is disabled while
  the last step is one. The editor reports a first or
  consecutive Approval step on its instructions. The decision sits in the waiting
  Approval step's pane, outlined in amber: what to check, the reviewed step's result
  and files, earlier decisions with their notes, a notes field, and the allowed
  decisions: Approve, Request changes (enabled once notes are written) and Reject
  (confirmed first). A run waiting at an Approval step opens on that step, and a round
  that opens while the viewer is on the run overview opens it the same way; the
  overview links to it, and a decided round returns the viewer to the overview.
  Viewers see the pane without actions. The step rail marks Approval steps with a person icon and shows
  "round N" on a step that ran again; that step's detail lists its earlier rounds.
  A rejected run reads "Run rejected" with its reason. The approvals inbox lists
  runs waiting at an Approval step ("Approval step N · name"), and the Workflows
  badges count them for those who may decide.

Migration `b7e2c41d9a63` adds `workflow_step_approval`, numbers step results by
round (`workflow_checkpoint.round`, `superseded_at`) and adds the `REJECTED` run
state. Its downgrade cancels runs waiting at an Approval step, turns rejected runs
into failed ones and keeps only each step's current round. Versions that contain
Approval steps cannot be read by an API without this change, since steps reject
unknown fields; versions without them are stored as before.

## Organization ownership migration (AF-439)

Migration `e4b439a1c7d2` follows `3f9f88255e3b`. Snapshots are not rewritten and
the schema version stays 1; the pod-facing `/workflow-runtime/v1` routes, the
`workflow.run.changed` event, attempts, checkpoints, history and approval
requests are unchanged. No Agent update or restart is needed.

| Table | Change |
| --- | --- |
| `workflow` | Adds `organization_id` (required, cascades with the Organization), filled from the workflow's Agent. |
| `workflow` | Adds `created_by_membership_id` (nullable, set to null when the Membership is removed), filled with the Membership of whoever saved the workflow's first version while they are still a Member of the Organization, else the Organization's Owner, else its earliest Admin. |
| `workflow` | Adds `default_agent_id` (nullable, set to null when the Agent row is removed), filled with the workflow's Agent unless that Agent was already deleted. |
| `workflow` | Drops `agent_id`. |
| `workflow_run` | Adds `agent_id` (required, cascades with the Agent), filled from the workflow's Agent, and the nullable `title`. |
| `permissions` | Adds `workflow.manage`, granted in code to Organization Owners and Admins. |

`workflow_execution_scope_guard()` is replaced: on insert a run's Agent and its
initiating Membership must both belong to the workflow's Organization, and
`agent_id` joins the pins that cannot change afterwards. Workflows whose Agent
was deleted before the migration are kept as ordinary Organization workflows
without a default Agent, and their runs become readable again as runs on an
archived Agent.

The downgrade is lossy. A workflow gets one Agent back: its default Agent, else
the Agent of its latest run. Workflows with neither are deleted, runs made on any
other Agent are deleted, and creators, default Agents and run titles are dropped.

## AF-389 acceptance dependencies

PR [#326](https://github.com/aai-labs/agent-barn/pull/326) is merged into
staging. This local integration slice closes automatic replay of failed/expired
attempts and repeat trigger admission after restart. Live Agent-session execution
and run-read-policy coordination still need acceptance.
Callback/storage fencing does not prove tools stopped or that external writes are
safe to repeat. Artifact and run reads retain the current `agent.read` boundary.

## File workflow inputs and results

A saved input with `type: "file"` accepts exactly `{artifact_id, checksum}` at run
start. People select a READY artifact belonging to the Agent chosen for the run or upload through
the existing human artifact stage/content endpoints. Upload does not start a run;
leaving the start screen keeps a successfully uploaded Agent artifact under ordinary
retention. Failed uploads never become selectable. The start screen retains prior
selections after upload/start failure and disables starting during uploads.
File inputs span the form width, with separate artifact-selection and upload
actions. A selected shadcn Attachment card exposes download and removal; removal
clears the input without deleting the stored Agent artifact. Uploads show their
pending attachment state without replacing a prior selection until publication
succeeds. The native file control is hidden behind the labeled upload action.

Run start checks `agent.update`, resolves current scoped ownership and READY state,
validates the lowercase SHA-256, and acquires run pins in the same transaction as
run creation and its outbox event. Any invalid selection rolls back all pins and
the run. It records canonical filenames/sizes alongside IDs/checksums in immutable
`inputs`; callers cannot supply those metadata fields. Same-request retries reuse
the original run; changed file identity/checksum conflicts. At most 16 file inputs
and the shared 16,000-byte run file-reference budget apply. No database migration
is needed: existing immutable JSON snapshots/inputs and artifact references carry
the additive fields; schema-v1 text definitions keep their behavior.

Each handoff contains a deduplicated manifest of run inputs and accepted earlier
checkpoint outputs. The trigger retrieves actual bytes into a fresh hidden
workspace directory (`.workflow-files-*`) using UUID filenames, checks each pinned
checksum, and supplies verified local paths to the step. Retrieval requests carry the attempt ID and must
find an active pin for that run; current initiator, Agent, generation and deadline
are checked before each new link and again after downloads before runtime start.
Download, integrity or admission failure prevents starting the session and parks
the run rather than silently substituting summaries. The final assembled prompt must fit 64,000 UTF-8 bytes and is checked before downloads. Up to four files are retrieved concurrently within a shared 120-second deadline; every manifest file remains required because the workflow has no per-step file selection. A failed or unavailable file therefore prevents that step from starting. Temporary inputs are removed when the trigger finishes and abandoned directories are cleaned at trigger startup. A directory deletion failure logs a warning and leaves that directory for a later startup to retry, while cleanup of other directories and trigger server startup continue;
the Agent running the step remains a shared filesystem/trust boundary, not a session sandbox.
Hidden temporary inputs follow the [file-sync exclusion rules](sync-provider/README.md#what-syncs):
the sync helper does not mirror them or offer provider edits to that transient path.
Already issued bearer URLs and bytes already read retain the existing artifact
revocation limitations.

Completion persists exact published output references in the accepted
checkpoint, with the legacy step output description when the version has one.
Every published file is downloadable, regardless of what the goal asked for. The Agent chooses whether the
requested deliverable needs files and reports unmet criteria if it cannot produce
or publish them. There is no author-selected file type or file-count completion
gate. Earlier files are available as inputs; they are not silently promoted to
final outputs. The service verifies published bytes, not whether a file's content
satisfies free-text criteria. `steps[].artifacts` exposes accepted checkpoint outputs;
`final_artifacts` contains only the successful last checkpoint's files and
`final_output_description` reflects the last step's legacy output description
and is null for versions saved without one. Failed/unfinished
attempt publications remain visible separately as attachments, never as accepted
or final results.

The result view shows Run input files and Final outputs. A selected step shows
Step input files (including earlier accepted outputs) and Step outputs. Each
output appears once within its view, using the same icon cards as Agent Artifacts
and input selection; checksums remain internal to immutable references and byte
verification. Fresh authorized downloads retain file-specific failures. An
**All artifacts** navigation item below the steps opens the run-wide publication
collection, including unfinished-attempt files, with accepted step/final outputs
labeled. This collection is separate from the summary/step panes.
The selected view is one continuous bordered panel: summary/detail, file sections
and timing are grouped inside it with internal separators. The panel stretches to
at least the navigation height, so a desktop connector always meets its visible
edge even when file sections are absent or the artifact collection is short.
Connectors are hidden in the stacked mobile layout.
Run input and output pins use the shared artifact lifecycle: paused/blocked runs
retain them; success/cancellation releases them transactionally and starts the
ordinary retention period. Cancelling or losing access fences new handoffs,
workflow links, publication and completion without undoing tools or retracting
previously issued bearer links. Cancel a parked run to release its pins. Text-only
workflows continue without storage. The Agent must not present an unpublished
path or prose as a downloadable file when publication fails.
