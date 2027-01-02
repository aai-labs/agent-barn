# Runtime and Deployment Architecture

## Read when

Read before changing Agent Restore Point Jobs, Hermes/OpenClaw behavior, agent Kubernetes resources, runtime images, telemetry configuration, Helm charts, deployment workflows, or service versions.

## Agent runtime assembly

Workflow steps have no separate assembly path. Each step runs as a new session in
the running runtime of the Agent chosen for the run, started through the Agent's private trigger
server (`api/domains/agents/scripts/agent-trigger-server.py`, port 8082), so the
Agent's own tools, Integrations, approval mode and spend limits govern it. The
[workflow feature](../features/agent-workflows.md#wf02-execution-and-outputs)
owns admission and text-checkpoint invariants; [operations](../guidelines/operations.md#workflow-execution-wf02)
owns installation prerequisites.

Both runtime builders mount the shared `agentbarn-artifacts` CLI. They append its
instructions to AGENTS.md when artifact storage is configured at Agent start.
Enabling storage requires restarting existing Agents to load those instructions;
the per-step workflow prompt checks current API storage configuration live. The runtime Secret contains a purpose-separated
per-start Agent service capability and no bucket credentials. File publication
and sharing follow the [artifact contract](../features/agent-artifacts.md), using
existing native messaging tools and policy. The [Garage setup](../guidelines/operations.md#agent-artifact-storage-garage)
supports text-only operation when storage is unavailable. Normal local startup
requires Garage and the purge worker in the
main Compose project, without a profile opt-in. The Garage chart owns persistent
replicated storage; operator bootstrap owns layout and private control-plane
configuration. Agent creation atomically queues per-Agent storage requests; post-response API work
provisions them. The existing purge worker recovers persisted requests and reclaims
deleted-owner buckets. Both receive the private
management credential; other workloads and Agent runtimes do not. Neither uses a
shared data key. Local Compose storage uses named volumes and ignored private
configuration. Garage remains private: Compose publishes loopback-only S3 and native-management
ports, while API/purge use service DNS; application Helmfile leaves Garage ingress
disabled. Garage is an unconditional Helmfile release in all application deployments;
initial operator bootstrap is required before deploying. Download links use the existing app origin and the API streams bytes,
with opaque signed authority generated and validated by the storage adapter.
There is no app-managed download token issuer or separate public storage URL.
See [Garage operations](../guidelines/garage.md).

Starting an agent is an API-orchestrated deployment flow:

1. Load the organization-owned agent and its pinned template version.
2. Render template Markdown with the agent identity.
3. Decrypt Agent Secrets used by tool Integrations; gateway-owned Communication Connection credentials stay in Communications, while enabled native Connection credentials are projected into the selected Agent runtime.
4. Select Hermes or OpenClaw runtime builders.
5. Combine explicitly assigned skills with eligible built-in provider skills.
6. Resolve per-binding isolation and materialize aai-cli, gog and Firecrawl artifacts through the tool adapters.
7. Append tool pointers, integration policy, and unconditional runtime behaviour policies to rendered Markdown.
8. Generate fresh Ingest and Communications protocol credentials, and an Agent Memory credential when opted in.
9. Build ConfigMap, Secret, PVC, Service, and Deployment resources, including the runtime-neutral communications adapter and any enabled native gateway configuration. The agent container's CPU and memory come from the Agent's [Agent Size](../features/agent-sizes.md), resolved at this start. An OpenClaw Agent with [Browser](../features/agent-browser.md) on and a size that holds one also gets `browser-setup.sh`, which `start.sh` runs in the background to install agent-browser and Chrome onto its volume, and a Browser section in `AGENTS.md`; a Hermes Agent's Secret points Hermes at the Chrome in its image.
10. Apply resources through the Kubernetes client and mark the Agent running.
11. Record the effective runtime image and configuration version.

Runtime behaviour policies are appended to `AGENTS.md` rather than stored in a template, because both runtimes auto-load `AGENTS.md` into the startup system prompt. `build_platform_policy_md` in `api/domains/agents/runtime_policy.py` returns them in a fixed order: platform rules (which text wins), file delivery (only with a native chat Connection), chat commands, working with people, Role Scope and scheduled runs. They carry no role-specific wording, so custom and forked templates inherit them, the role-scope policy defers to whatever role the agent's own template defines, and the platform-rules block says the sections Agent Barn adds win over the template's text, except on what the agent's job is and how to use a custom API. The working-with-people block also says it wins over every other section on its points. Hermes drops a whole `AGENTS.md` that its injection scanner flags, so `../../api/runtime_tests/test_hermes_platform_policy.py` runs the image's scanner over these sections and the integrations block.

Both runtimes cap each auto-loaded context file and keep only its head and tail past the cap, so the appended sections take room from a template's own `AGENTS.md`. With every section enabled (an integration, Google Workspace, local tools, a native chat Connection, scheduled runs, Tasks, artifact storage, Agent Memory, a browser, a Custom API connection with the "Connecting an API" section, an MCP server and workflows) they come to 23,408 characters, and `api/tests/unit/test_agents_md_budget.py` holds them to a 23,500-character budget. OpenClaw's own default cap is 20,000 characters per file, which left a production template of about 12,000 characters with only a digest of its middle. The generated OpenClaw config therefore sets `agents.defaults.bootstrapMaxChars` to 40,000 (`OPENCLAW_BOOTSTRAP_MAX_CHARS`), leaving about 16,500 characters for a template, and `agents.defaults.bootstrapTotalMaxChars` to 80,000 across all bootstrap files so a full `AGENTS.md` does not crowd out `SOUL.md` and `MEMORY.md`. Bots inherit both from the gateway defaults. OpenClaw truncates without an error, so when the assembled `AGENTS.md` is longer than the per-file cap, Agent start logs a warning naming the Agent and both sizes, and the Agent page warns until a start fits (see [`agents_md_over_limit`](../features/agents.md)). Hermes sizes its cap from the model's context window (6% of it at four characters a token, never below 20,000), which is above 40,000 for models of about 167,000 tokens or more, and logs its own truncation warning, so its config does not set one.

OpenClaw drops every image sent to a model that doesn't declare image input. At each start `ModelImageLookup` (`api/domains/llm_providers/model_images.py`) decides what the generated config declares in the model's `input`: an OpenRouter model takes images when OpenRouter's catalogue lists `image` among its `input_modalities`, and a stored model when LiteLLM's entry under its price key has `supports_vision`. Otherwise, as for a Custom connection's models or while the source can't be read, the config declares text only and the Agent starts without images. When OpenRouter can't be read, the lookup uses the last catalogue the process read, if it has one, and doesn't ask again for a minute, so an outage costs a start one timeout rather than one per lookup. Each Bot is decided by its own model. `../../api/runtime_tests/test_openclaw_image_input.py` proves both cases on the real image. This is about OpenClaw only: the Hermes config does not change.

A Kubernetes/runtime start failure can place the Agent in `ERROR`; successful start clears the prior lifecycle error. The OpenClaw image carries the shared libraries a headless Chrome loads but no browser, and the Hermes image a Chrome that stays hidden until Browser is on; why is in [Agent Browser](../features/agent-browser.md). Hermes and OpenClaw Deployments repair ownership of their root-mounted persistent state in a root init container before starting their non-root runtime, and pre-create Hermes' `workspace` subPath. The agent container runs `start.sh` under tini, which the generated command keeps as PID 1, so SIGTERM reaches setup and the runtime and a stop does not wait out the grace period. OpenClaw pods keep the Deployment name as their hostname: OpenClaw holds a startup-migration lease in its state database while it boots and releases a dead owner's lease early only when the owner's hostname matches its own, so with a new hostname per pod, an Agent stopped mid-migration could not start again until the five-minute lease expired. Hermes base-image CI starts the real image against a fresh root-owned Docker volume, executes the generated init-container command as root, then proves the default `hermes` user can create the startup directories and write through the persistent workspace. Isolated Google Workspace uses a ConfigMap-mounted gog wrapper installed by `gog-setup.sh`; direct Google imports credentials into its disposable keyring. The [integration contract](../features/integrations.md#credential-adapters) owns these routes. Connection validation and provider-session failures instead update that Communication Connection's observed health and do not change Agent lifecycle.

The agent container's resources are its Agent Size, read from the catalog at every start (the size the Agent's Organization chose for it, else the default; see [`../features/agent-sizes.md`](../features/agent-sizes.md)); the start records the values in `Agent.running_resources` beside `running_model`, and stop clears them, and rendered by `container_resources` in the same units the builders always wrote, so the seeded Standard size produces the same pod spec Agents had before sizes existed. Requests and limits are kept apart because the namespace quota binds on `requests.memory`. The root `fix-pvc-owner` init container does not follow the size: it keeps a fixed block (`INIT_CONTAINER_RESOURCES`, the pre-sizes values), since without one the LimitRange fills in its larger default and a pod is charged the larger of its containers added up and its biggest init container. A size below Standard is therefore still charged Standard's request while it starts. OpenClaw's V8 heap follows the cgroup limit, so a larger size gives it more heap with no other change; CPython never reads the limit, so for Hermes it is a hard cap on the working set.

Command approval (the persisted `approval_mode` field) reaches each runtime differently. On Hermes, `builders/hermes.py` maps `manual`→`manual`, `auto`→`smart`, and `off`→`off` into the Hermes `approvals.mode` config.

On OpenClaw, `tools.exec.mode` stays `full`, so OpenClaw itself never asks, and the `agentbarn-approvals` plugin decides in OpenClaw's `before_tool_call` hook for the `exec` tool. `build_openclaw_gateway_config` gives the plugin the Agent's mode, and a Parent Agent's config carries one mode per Bot, keyed by the OpenClaw agent id (`main` for the Parent Agent). `init-openclaw.js` replaces the plugin's saved entry at every start, so a changed mode replaces the previous one. For each command the plugin:

1. Refuses it when it matches the always-blocked list, in every mode: recursive delete of `/`, a system folder or the home folder, formatting a disk, overwriting a raw disk, a fork bomb, killing every process, and shutdown or reboot. The list follows Hermes' `HARDLINE_PATTERNS`.
2. Runs it in `off`.
3. Refuses it when it touches OpenClaw's own settings or files (below).
4. Asks the decision model in `auto`, and in `manual` when nobody can answer. `run` lets the command go ahead and `block` refuses it.
5. Asks the person otherwise (below). It refuses the command when nobody is there. A missing or unknown mode asks as `auto` does.

Somebody can answer when the turn came from the web channel (Web Chat, Email and Workflow steps), or from a channel message with a sender that is not a listen-in room event. Schedules, sub-agents and `BOOT.md` have nobody.

To ask in Web Chat and Email, the plugin posts the question to `/approval` on the local listener of the Agent's own runtime adapter (`communications_live_events.py`; each Bot's port is in the plugin's `agentPorts`) and waits for the response. The question shows the command, then `elevated`, its node target, its folder and the names of its `env` values. The adapter:

- finds the turn running for that session, or answers `404`, which is how a Workflow step, which no adapter runs, is told apart from Web Chat;
- posts the question as a reply with an `approval`, then renews the claim with `awaiting_input=true`. While that is set, the API releases only messages accepted after the latest question, on both runtimes. Earlier ones stay queued and get their own turn afterwards;
- takes a button press or a typed `approve`, `allow for this conversation` or `deny` as the answer, and asks again when the message is none of the offered ones;
- ends the question without an answer when the time is up, the turn is stopped or the plugin hangs up. A later press of that button answers nothing.

In Slack, Telegram, Discord, Teams and WhatsApp the plugin sends the question itself, through OpenClaw's own channel adapter, to the conversation and thread the last message came from. It remembers those per session from the `message_received` and `before_dispatch` hooks. An answer counts only while the question is open, and only from the same session or, for a button, through the same channel account:

- **Buttons** arrive at the plugin's interactive handler after OpenClaw has checked that the sender may talk to the Agent. A press on a closed question is told so. Discord buttons stay usable until the question closes. Slack apps created before the manifest turned on Interactivity need it switched on.
- **Teams buttons** arrive as a message whose text is the button's value, so the plugin reads them in `before_dispatch`. OpenClaw drops a channel message that does not mention the Agent, and a press carries no mention, so the API relay adds one to presses of these buttons (`runtime_relay_payload`). The question stays as it was, and the plugin posts what was decided below it.
- **WhatsApp** has typed answers only. In the owner's own chat the question starts with the same prefix as the Agent's replies.
- **Typed answers** are the same words as in Web Chat, with or without a mention. In Slack and Telegram rooms other messages go to the Agent as usual. In a direct chat, and in Discord, Teams and WhatsApp rooms, the plugin keeps such a message from the Agent and repeats which answers count, in a room once per person and question. It sends that itself, because OpenClaw holds a hook's reply back while the turn runs. The question says how to answer in a room: mention the Agent in Slack, Telegram and Teams, reply to the question in Discord and WhatsApp.
- **Slack Connections whose direct messages are limited to listed people** let only those people press buttons in channels. That is OpenClaw's rule; the question says so, and others type their answer.
- **Later messages in Discord, Teams and WhatsApp.** OpenClaw 2026.8.2 finishes a message only after the earlier turn of that conversation, and holds the ones behind it. Without help only one message would arrive while a question is open. The plugin therefore removes that conversation from OpenClaw's reply order (`openclaw.foregroundReplyFences`, an OpenClaw internal) when it asks. Check this when the OpenClaw version changes: if the internal is gone, a second answer waits until the question expires. One case remains: a message sent while the Agent works, before the question, still holds the ones behind it. Typed answers, and Teams buttons, then don't arrive, and the command is refused when the time is up. A Discord button press does arrive, but OpenClaw can then skip the command in favour of the newer message.
- **Bots** cannot answer in Slack, Telegram and Discord. OpenClaw drops their messages unless a Slack Connection lets bots in; there `agentbarn-slack-access` looks the sender up, and only a confirmed person counts. In WhatsApp a bot is an ordinary account, so the plugin cannot tell it apart.

For a **Workflow step** the plugin asks the step's own trigger server, a Bot's through the port in `stepPorts`, and the decision is made on the run page. See [OpenClaw steps](../features/agent-workflows.md#openclaw-steps).

In every app the question shows at most 1,500 characters and says how many are left out. When there are details such as a folder, 1,000 are for the command and 500 for the details, so neither hides the other. Control, text-direction and other invisible characters appear as codes such as `\u{202e}`; the command itself is unchanged. Text a chat app would turn into a mention or a link is defused, in the question and after it is decided. These questions are not written to the Journal.

An email is matched by its first line, which the API sends with the claim as `answer`, because the text the model gets carries framing. This holds for Hermes too.

All commands of one model reply share one five-minute window, counted from the first check. After a question nobody answered, the turn asks no more, so a model that retries cannot keep it waiting. OpenClaw asks about them one after another and ends a turn that makes no progress for about six minutes. It gives a `before_tool_call` hook 15 seconds unless the plugin sets its own limit, so this one asks for 330. The time spent waiting does not count towards the adapter's 15-minute limit for an OpenClaw turn. `session` answers are kept in the Gateway's memory, so a restart forgets them. The adapter runs each OpenClaw turn on its own thread, so a waiting conversation does not hold up the others. On both runtimes it frees the conversation before it reports a turn complete, and then claims again at once, so a queued message starts its own turn.

The API writes `approval_requested` to the Journal when a question is posted, and `approval_answered` when the adapter reports an answer, for Web Chat and Email on both runtimes.

The plugin asks `POST /ingest/v1/agents/{agent_id}/command-check` with the Agent's own ingest key (a Bot uses its own), and waits at most 10 seconds. `CommandCheckService` (`../../api/domains/agents/command_check.py`) masks known secret shapes in the command and in the message that started the run, asks the platform's decision model with a 4-second limit, and bills the Agent. Only `run` at 80% or more counts as a yes. These always count as `ask`: a failed call, an answer outside the three, a command over 8,000 characters, masking that could hide what the command does, and a command with its own `env`, `elevated` or a node target, which the model does not see. The model reads the command's text only, not the scripts it starts.

In `auto` and `manual` the plugin also closes the ways around that check:

- `write`, `edit` and `apply_patch` cannot change anything under `~/.openclaw` except the Agent's own workspace and `media`.
- `process` and `terminal` input to an open shell always asks in `auto`, and in `manual` unless the conversation is allowed, because the decision model cannot judge fragments. It is refused when nobody is there or the Agent cannot ask. Listing, reading and stopping still work.
- `automations` (alias `cron`) cannot create, change or run a job that OpenClaw starts without a tool call: a `stream` or `on-exit` schedule, or a `command` payload. Commands inside a `script` job do reach the plugin, so those jobs stay.

`init-openclaw.js` does the rest at every start. It drops saved `plugins.enabled` and `plugins.deny`, which would keep the plugin from loading. When any Agent in the pod is not on `off`, it restores the `hooks.internal` list to Agent Barn's own, because a hook runs code outside any tool call, and it pauses the unchecked jobs of Agents that are not on `off` in OpenClaw's job store (`~/.openclaw/state/openclaw.sqlite`), before the Gateway can start them. The paused ids are kept in `~/.openclaw/agentbarn-approvals/paused-jobs.json`. The plugin pauses such a job again if something enables it while the Gateway runs, and resumes the remembered ones once their Agent is on `off`.

The list is a text check, not a sandbox: a command can be written so that it does not match, and an approved script can do anything the Agent can. [`openclaw-approvals/CHANGELOG.md`](../features/openclaw-approvals/CHANGELOG.md) tracks what is still missing.

Alongside the mode, the generated config pins `approvals.timeout`, `approvals.cron_mode`, and `approvals.single_query_mode` to the pinned image's own defaults. This changes no behaviour today; it stops a runtime upgrade from moving the approval policy silently. `unattended_mode` is deliberately not emitted — v2026.8.19 does not read it, so writing it would be a no-op rather than an error. Headless approval policy therefore remains `deny`: a cron or heartbeat run that trips a dangerous-command gate is refused immediately rather than waiting out the timeout, because no human is present on those paths to answer. `BOOT.md` is the exception — it is driven through `/v1/runs` by `boot-run.py`, which the runtime treats as an interactive gateway session, so a flagged startup command parks awaiting an approval no one is watching for until the timeout denies it. Keeping startup work clear of flagged commands is the practical remedy. The image smoke test asserts each of these keys is still recognised, so an upgrade that renames one fails on the version bump rather than on a live Agent.

Hermes answers an approval with `always` by appending the pattern to root-level `command_allowlist` in its own `config.yaml`, which lives on the Agent PVC at `/opt/data/config.yaml`. `start.sh` therefore merges that file rather than copying over it: every settings-derived key is reasserted from the ConfigMap, and only `command_allowlist` is carried forward from the previous boot. The direction matters in both senses — copying over it revoked every permanent approval on each pod restart, while preserving the whole file would freeze an Agent on the model, approval mode, and plugin set it first started with, so a user could change a setting, receive a 200, restart, and observe nothing. The merge writes through a temporary file and renames, and any failure falls back to the original copy so a malformed persisted config cannot stop the runtime from booting.

Every Hermes LLM call reaches the in-pod proxy on port 8090 with the Agent's LiteLLM key, delivered as `OPENAI_API_KEY`. Most auxiliary tasks are pinned to `provider: custom` (`_HERMES_AUXILIARY_TASKS`): on the default they resolve through the `openrouter` provider, find no OpenRouter key and send a placeholder. `curator` and `background_review` stay unpinned (`_HERMES_RUNTIME_INHERITING_TASKS`). They fork the Agent and resolve their key through Hermes's runtime provider, which sends `OPENAI_API_KEY` only to OpenAI hosts, so pinning them is what sends the placeholder. The proxy reports any 401 as an invalid or expired key, so a 401 on one thread while others succeed points at key resolution, not the key. `../../api/runtime_tests/test_hermes_auxiliary_credentials.py` checks every task against the real image.

An `always` grant is broader than it reads. For a dangerous-pattern finding Hermes stores the pattern rather than the command, so one grant approves the whole category — every `python3 -c`, `node -e` and `bash -c` after a single click on one of them — and the pinned image consults the allowlist before it branches on `approvals.mode`, so a grant made in `smart` would silence `manual` too. Manual mode therefore always asks. Grants live in an Agent Barn-owned file beside the config, `agentbarn-command-allowlist.json`, which each boot unions with anything Hermes wrote since; they are handed to Hermes only when the Agent is not in manual mode, and return when it leaves manual mode. The runtime adapter receives the mode as `APPROVAL_MODE` in the runtime Secret: in manual mode it offers only `once` and `deny`, and in every mode it accepts only an answer that was actually offered, so a typed `always` cannot create the grant the buttons withheld. The pinned endpoint itself accepts any of the four answers regardless of what it offered.

For gateway-owned Web Chat/Email delivery, progress visibility (the persisted `verbose_mode` field) is Hermes-only for a different reason: it isn't a missing config mapping, it's a missing transport. Hermes's `/v1/runs` API exposes mid-turn `tool.started`/`subagent.*` events over HTTP, which `communications-runtime-adapter.py` relays through the shared gateway protocol as stored progress replies only when `verbose_mode` is set; the live status below does not depend on it. OpenClaw has the same kind of signal internally (`onAgentEvent` emits `"tool"`/`"thinking"`/`"item"` streams), but neither of its external HTTP surfaces (`/v1/chat/completions`, `/v1/responses`) forwards anything but the final assistant content and a terminal lifecycle event — there is no HTTP channel for the adapter to read progress from. The `agentbarn-live` plugin now bridges those events to the adapter for live updates (below), but the adapter does not yet turn them into stored progress replies, so the API still rejects `verbose_mode=true` for an OpenClaw Agent rather than accepting a setting with no effect. Native chat progress is owned by each runtime's provider adapter. Shared-protocol progress is a separate follow-up.

A Hermes run stops at `agent.max_turns`. The builder writes the Agent's own `max_turns` there when it has one and `HERMES_DEFAULT_MAX_TURNS` otherwise; the [Agents contract](../features/agents.md#invariants) owns the setting and its bounds. OpenClaw has no equivalent runtime setting, so the API rejects the field for OpenClaw Agents rather than storing a value nothing reads.

The generated config enables Hermes `compression`. The pinned image never resets a chat session on its own (`session_reset` defaults to `none`), so a Slack DM or thread keeps its whole history; with compression off, a long one outgrew the model's context window and the Agent answered only with an overflow warning. Compression summarizes the older turns through the `compression` auxiliary task, which reaches the in-pod proxy like the other pinned tasks, and compacts in place (`compression.in_place` defaults to true), so the session id that the telemetry, observer and Tasks plugins key on does not change.

Hermes uses `/workspace` as its terminal working directory while its managed state remains under `/opt/data`. Agent Barn materializes assigned Skills under `/workspace/skills` and declares that directory in Hermes' `skills.external_dirs`, because the runtime's native discovery root is `/opt/data/skills`.

Opted-in Agent Memory configures each runtime's pinned Hindsight provider alongside native memory during assembly. Startup replaces stale provider settings and keeps the per-start credential in environment variables; a bounded authenticated health wait lets the API persist that credential before provider initialization. See [Agent Memory runtime integration](../features/agent-memory.md#runtime-integration) for plugin versions and behavior.

Both runtimes ship `scripts/file-sync.py` and a `file-sync-rules.json` rendered from `api/domains/file_sync/rules.py`. As the last setup step before the ready file, `start.sh` runs `file-sync.py --once`, which always exits within 60 s and is never fatal, then starts it in the background. Changes to either file affect both runtime manifests. See [Agent file sync](../features/sync-provider/README.md#agent-file-sync).

### Runtime versions

On successful start, Agent Barn records the effective image reference and the manifest fingerprint and applied IDs for the Agent's runtime. A rollback pin overrides the platform image at start. The update check always compares against the platform target for that runtime, so restarting a pinned Agent preserves the pin and the update offer. Stop clears both recorded values. See [Agent lifecycle](../features/agents.md) for the user-facing contract.

The API image build compiles [immutable changes](../../api/runtime-changes/) into a manifest per runtime. A source checkout without the generated file compiles once at process startup. Restart local API processes after adding entries. The fingerprint covers sorted IDs. A match avoids comparing individual IDs. Otherwise only IDs present in the target and absent at start contribute to the offer. This works for concurrent additions in either merge order and ignores changes absent from an older target during rollback. Legacy snapshots get a generic offer because their missing IDs are unknown.

Add one JSON file per change, named with a unique lowercase slug such as `2026-12-19-af-123-file-sync.json`. Use a ticket or another distinguishing suffix so parallel branches never reuse a name. Never edit, rename or remove a published entry. Add a new one for a correction that changes startup behavior.

```json
{
  "runtimes": ["openclaw", "hermes"],
  "category": "fix",
  "priority": "recommended",
  "summary": "Retry interrupted file transfers."
}
```

Select one runtime for a specific change and both for a shared change. Categories are `feature`, `fix`, `performance`, `security` and `improvement`. Summaries are user-visible plain text up to 240 characters. Use `required` for critical changes, `recommended` for ordinary updates and `passive` for changes that can wait for the next start. [CI checks](../guidelines/testing.md) enforce coverage on common startup paths.

Changing a platform image reference already signals an update for that runtime. Publish immutable references because replacing an image under the same tag cannot be detected. Keep per-Agent settings out of the platform version. Reads compare recorded values directly, without inspecting source files or querying a registry.

Integration credential setup is a startup gate on both runtimes: failures in aai-cli/gog setup terminate startup. Corrupt/missing key-store pairs must be repaired or the affected sign-in reconnected; an Agent never starts with unproven credential cleanup. This deliberately replaces degraded-tool startup. Explicit isolation changes preflight before interruption and retain failed intent for recovery. The [restart, source-generation and SharePoint handoff contracts](../features/integrations.md#restart-and-recovery) own the state/order rules. SharePoint boot import runs after old-pod termination and before the Agent process starts; repeated container boots use the completed generation idempotently. No pod-exec RBAC is required.

## Runtime-neutral communications

Both Hermes and OpenClaw consume the same versioned Communications protocol for gateway-owned Connections. A sidecar-style runtime adapter opens an authenticated, outbound Server-Sent Events control stream to Communications. A `delivery_available` wakeup makes the adapter claim durable inbound Communication Deliveries and invoke the runtime's local API with a Connection-scoped session key, submit the reply against the source delivery, and complete the delivery. OpenClaw uses its chat-completions endpoint; Hermes uses `/v1/runs` so command approvals and progress remain available. Inbound and outbound claims and expired-lease recovery select only gateway-owned Platforms, including when old chat Deliveries remain in the database. Native Connections receive provider credentials and transport configuration at Agent start on both runtimes. Because the shared adapter is copied into the Python 3.12 OpenClaw image and the Python 3.13 Hermes image, Ruff targets its source to Python 3.12 and a source-parse test guards the oldest image grammar.

Agent Webhook triggers use a separate immediate path. The product API calls an authenticated private listener on port 8082 of the target Agent Service; it does not create a Communication Delivery or wait for a runtime claim. The listener durably deduplicates the dispatch generation on the Agent volume, creates or recovers a deterministic one-shot job in the native Hermes/OpenClaw scheduler, and returns `202` only after the scheduler accepts the run. Hermes/OpenClaw then owns execution and final delivery through the selected native Slack, Discord, Telegram, or Teams configuration, or creates the job with delivery switched off when the webhook has no channel post. Agent Barn records submission success or failure only and receives no execution callback.

Authenticated legacy runtime calls to `/communications/v1/agents/{agent_id}/messages` return terminal `410 Gone`: gateway-initiated sends are retired and create no Delivery or transcript. Only an authenticated retirement handler remains, hidden from OpenAPI and ignoring the obsolete request body. Remove it after deployed bridge clients have restarted onto bridge-free configuration and legacy submissions have ceased; see the [rollout cutoff](../guidelines/operations.md#native-runtime-gateway-rollout). Native ordinary replies and scheduled delivery belong to the runtime. OpenClaw also exposes its native `message` tool for explicit sends, thread replies, and messages to other native conversations. Its message-action and cross-context policies and the provider's permissions govern those sends; Connection allowlists govern inbound admission, not a gateway-enforced outbound recipient list. The pinned runtime allows other conversations on the same provider and blocks cross-provider sends from a bound chat unless explicitly enabled. Existing native message restrictions remain in the saved configuration. Runtime assembly no longer mounts or starts the messaging bridge, CLI wrapper, execution binding, or spool drain. The initiated-message service, repository, destination/context DTOs, and execution-token signing/issuance are removed. Web Chat/Email claims retain their delivery and attempt identity without an initiated-send execution token. Historical envelope origins and submission identity columns remain for retained history; native queued Deliveries have been cancelled by the retirement migration described below. Physical schema contraction requires the separate [deployed-consumer cutoff](../guidelines/operations.md#native-runtime-gateway-rollout).

Hermes and OpenClaw own scheduled chat delivery through native origin or explicitly configured home targets. Hermes' image no longer patches the scheduler to capture completions or suppress native sending; OpenClaw no longer registers a custom `agent_end` messaging hook. Scheduled pushes to Web Chat and Email are unsupported; their ordinary claim/reply, approval, progress, cancellation, and history paths remain in the shared adapter. Hermes still submits non-empty `BOOT.md` through `/v1/runs` with the stable `agentbarn-boot` session identity. OpenClaw runs a non-empty `BOOT.md` once per gateway start through its bundled `boot-md` hook, in a temporary `agent:<id>:boot` session. The generated config enables that hook as the only internal hook (`hooks.internal.entries.boot-md`): the gateway loads no internal hooks unless `hooks.internal` is configured, so before this entry `BOOT.md` never ran on OpenClaw. Startup policy requires an explicit native home platform for new jobs: that HTTP session is not a chat destination.

On every start, `scripts/retire-messaging.py` removes only the managed `agentbarn-messaging` path, unlinking files and symlinks without following them. Required plugin-removal failures remain fatal. Hermes rebuilds its enabled plugin set through the existing config merge, preserving command grants; OpenClaw additionally prunes the retired plugin's allow/deny entries, load paths, enabled entries, and install record from its merged config. OpenClaw startup removes the stale `message` entry from saved `tools.deny`, preserving unrelated denies and native message policy. Official native packages, npm installation records and peer-link repair, observers, telemetry, schedules, and session history remain intact. Old spool files are left unread and never replayed. The startup audit reads Hermes/legacy OpenClaw `cron/jobs.json` and current OpenClaw SQLite job rows without altering them; it records ambiguous gateway-era routing by job ID in `retired-messaging-audit.json` and emits counts only. Malformed rows are isolated so later jobs are still audited; audit failures are advisory and reported as unreadable without contents. Disabled jobs, completed/paused Hermes jobs, and Hermes "No channel post" Agent Webhook one-shots (`agentbarn-hook-*` with `deliver: local`, by design) are skipped; webhook one-shots that post are audited like any other job. OpenClaw audits after configuration merge, accepts main-session jobs without delivery, and checks missing recipients against the effective native channel `defaultTo`; Hermes checks native home-channel environment values. Legacy routing and the no-home sentinel still require repair. See the [operator repair guidance](../guidelines/operations.md#native-runtime-gateway-rollout). Existing restore archive exclusions for retired plugin/config/spool artifacts remain for compatibility; startup also sanitizes older archives that contain them.

Each Hermes turn explicitly sends `resume_session: true` with the stable Connection/location/thread session identity. The Hermes base image carries `hermes-base/patch-run-session-history.py`: the pinned upstream endpoint otherwise persists under `session_id` but starts with empty history. The patch loads native SQLite conversation history, follows compaction lineage, preserves tool-call metadata, and fails on unavailable history storage instead of silently starting over. New sessions legitimately have empty history; a caller continuing known work (a workflow step resumed after an approval decision) sends `resume_require_history: true`, and an empty history is then refused with 409. Explicit caller-supplied history cannot be combined with resume mode. This requires deploying the patched Hermes image together with the adapter. Existing Hermes session data remains on the Agent PVC and becomes available again on the next turn; no database migration or transcript reconstruction is required. The image patch fails the build if its upstream source anchor changes. The image also carries `hermes-base/patch-bot-connected-status.py`, so a Bot's platform is recorded as connected in `gateway_state.json` under `<bot-id>:<platform>`; the observer reads only its own Bot's entries. `hermes-base/patch-bot-cron-delivery.py` makes a Bot's scheduled jobs use the Bot's own connections, and stops a Bot falling back to the default profile's connection. `hermes-base/patch-cron-toolsets.py` gives every scheduled job, a Bot's included, Agent Barn's compulsory toolsets (`agentbarn`, `skills`, `memory`, `terminal`) on top of its own list: Hermes's `cronjob` tool lets the model narrow a job to a few toolsets (`enabled_toolsets`), and jobs created that way lost the `agentbarn_task` tool, their Skills and memory; `terminal` is compulsory because Artifacts (`agentbarn-artifacts`), Agent Memory commands (`agentbarn-memory`) and integrations (`aai-cli`, `gog`) run through it. The job's own list still limits everything else; a job without one gets the cron platform's full set. Hermes's own cron policy still leaves out `cronjob`, `messaging` and `clarify`. The OpenClaw base image does the same for a scheduled agent turn's `payload.toolsAllow` (`openclaw-base/patch-cron-compulsory-tools.mjs`, at `runCronIsolatedAgentTurn`): a capped job keeps its list plus `agentbarn_task`, `exec`, `process`, `read` (Skills are `SKILL.md` files) and `memory_search`/`memory_get`; Agent Memory through Hindsight runs on hooks and needs no tool. A job without a cap, or with `*`, is unchanged. These patches fail the image build if the pinned Hermes source changes.

Protocol version 2 replaces continuous idle claim polling with that persistent control stream. Redis Streams carry content-free, Agent-scoped delivery and cancellation wakeups between API replicas; PostgreSQL remains authoritative for claims, leases, idempotency, cancellation, and reconnect replay. The server takes a Redis cursor before emitting an unconditional replay wakeup, so commits before the cursor are found by the durable claim and commits after it are found in the stream. If Redis is unavailable, signal consumers use a bounded fallback wakeup to replay durable PostgreSQL state instead of dropping deliveries or browser updates. Existing version-1 claim/reply/complete routes remain accepted while already-running Agents are rebuilt. The runtime adapter retains a bounded five-second safety claim poll so a lost Redis wakeup cannot strand a durable Delivery, and applies bounded exponential reconnect backoff after either an unexpected error or a clean control-stream EOF so a closed stream cannot cause a hot reconnect loop. Claims last 120 seconds. The adapter renews its live claim every 60 seconds while a turn runs, on both runtimes, and on Hermes also while an approval is pending; each renewal answers `{"cancel_requested": bool}`. Expired claims still use bounded retry and durable terminal failure status, except that an expired Web Chat claim ends at once. When the adapter starts, it posts to `/communications/v1/agents/{agent_id}/deliveries/interrupted`, which ends the Agent's Web Chat messages still in progress ([Web Chat](../features/web-chat.md#when-the-agent-stops)). It retries until the API accepts (`409` while the Agent is not `RUNNING`) or answers `404`, as an API rolled back to before this route does, then waits until the runtime accepts connections, and only then claims. Claim ordering and reply idempotency remain unchanged for both runtimes.

The runtime-control and Web Chat SSE responses use async body iterators, so an idle Redis stream read does not consume an AnyIO request-worker token. Web Chat's synchronous PostgreSQL reads are explicitly offloaded as short operations between signal waits.

Cancellation is durable before it is signalled. A cancelled source cannot enqueue a reply, and cancellation wins over a late successful runtime completion. A processing Delivery exposes `cancel_requested_at` immediately while its status remains `PROCESSING`, allowing Web Chat to stop showing it as awaiting a reply. The runtime adapter retains a bounded, expiring set of cancellation signals that arrive between claiming a Delivery and marking it in flight, closing that race without making Redis authoritative. A cancellation signal lost while the control stream was down, or to a failed Redis publish, is found from PostgreSQL: a renewal answers whether the turn was cancelled, and the adapter renews every in-flight claim as soon as the control stream reconnects, else at the next 60-second renewal. A cancel also stops the runtime's work for that turn. For Hermes the adapter calls `POST /v1/runs/{run_id}/stop`, or calls it as soon as `POST /v1/runs` returns when the cancel arrived while that call was in flight; Hermes interrupts the run and reaps the background processes it started. For OpenClaw the adapter closes the turn's blocking `/v1/chat/completions` connection, and OpenClaw aborts a run whose client disconnects: it makes no further model calls, but a command the run already started keeps running until it ends. When stopping the runtime's work fails, the adapter tries again at each renewal that still reports the cancel, until a stop succeeds. A turn whose claim is lost, because a renewal answers that the claim is gone or no renewal has succeeded for the 120-second lease, is stopped the same way, so a run whose Delivery may be claimed again does not keep working. The adapter counts the lease from when each successful renewal was sent, and cuts both its wait before the next renewal and that renewal's timeout to the time left. A separate watchdog stops the turn when the lease runs out, however long a renewal is still taking. A turn cancelled before its runtime call starts never makes the call, and a cancelled turn is completed as `CANCELLED` rather than as a runtime failure. Agent pods expose no Communications control listener or admin Service port.

A claim carries `live_updates` from the Platform Plugin; only Web Chat sets it. For such a turn the Hermes adapter sends what the turn is writing and doing with `PUT /communications/v1/agents/{agent_id}/deliveries/{delivery_id}/live`, whose body `{"text", "status"}` replaces both (`null` clears one). It collects `/v1/runs` `message.delta` text and sends it as `text` at most twice a second. A tool call or subagent event sends at once: the text written since the last step becomes `status` (whitespace collapsed, cut at 200 characters), else the step's progress line does, and `text` is cleared, because Hermes' final reply holds only the text written after the last tool call. New text clears `status`, and an approval request clears both. The API stores both on the Delivery (`live_text`, `live_status`) only while the Agent holds an unexpired, uncancelled claim (`404` otherwise, after which the adapter stops sending for that turn), publishes `message_changed`, and clears both when the turn posts a reply or completes. With `verbose_mode`, a step's progress reply is posted before its status, so the reply does not clear it. A reply publishes `message_changed` for both the reply and the message it answers, so the live text and the reply change together. OpenClaw keeps its blocking whole-reply call: its streaming chat completions can fail a turn when the runtime replaces text it already streamed, and the blocking call has no such path. Instead the `agentbarn-live` plugin (`../../api/domains/agents/scripts/openclaw/plugins/agentbarn-live/`), loaded on every OpenClaw Agent, subscribes to OpenClaw's `runtime.events.onAgentEvent`, maps each run to its session key from its lifecycle start or the first event that names one, and posts each tool the run starts, in order, to the adapter of the agent named in the session key (`agent:<id>:`): the Parent Agent's on `127.0.0.1:${AGENTBARN_LIVE_PORT}` (`8083`), and each Bot's on `8110 + slot`, which `bot-run.py` gives the Bot's adapter and the builder lists in the plugin's `agentPorts` config. Tools OpenClaw hides from channel progress are skipped. The adapter's listener and its routing to open turns live in `communications_live_events.py`, shipped beside the adapter on OpenClaw pods only. For a claim with `live_updates`, the adapter opens the turn for its session key while the blocking call runs, matching OpenClaw's `agent:<id>:<key>` form too, and sends each tool's progress line (`Running exec: date`) as `status`; it closes the turn as soon as the call returns, before posting the reply, so a late event cannot bring a status back. An OpenClaw turn has no live text: while any loaded plugin has a `before_agent_finalize` hook, and `agentbarn-tasks` has one, OpenClaw `2026.8.2` holds all assistant text, including text written before a tool call, until the run ends, so it would arrive only after the turn is closed.

Runtime is persisted as `agent_type`. Platform is not an Agent field: an Agent may be headless or own any number of Communication Connections independently of whether Hermes or OpenClaw executes it.

## Credential gateway

The credential gateway is a separate Deployment on `:8003` serving `/gateway/v1` (local host port `8004`), ships in the same image as the API, and holds the Gateway Token catalogue. It is deliberately not a route family on the product API: it sits on the request path of every agent tool call, so its availability, scaling, and blast radius are independent. It also serves the streaming MCP route that Agents reach [Organization MCP Servers](../features/mcp-servers.md#gateway-route) through.

A Gateway Token is a credential to Agent Barn, not to a provider. Agent start issues one per gateway-served `(Agent, provider)` pair and writes it to the pod Secret as `AF_GATEWAY_TOKEN_<PROVIDER>`; agent stop revokes them. Each Integration Plugin's `EgressMode` is the sole, permanent provider-level source of truth — there is no global switch and no duplicate provider list. GitHub, Jira, Confluence, Bitbucket, and Pipedrive use gateway proxying; SharePoint retains its native delegated profile and persistent refresh-token store.

Tokens are stored as SHA-256 hashes rather than encrypted, because the gateway resolves a presented token by lookup and never needs the plaintext. Shared-HTTP aai-cli profiles carry it as Bearer auth; the CalDAV transport carries it as its Basic-auth password. Every rejection — missing header, wrong credential class, unknown token, revoked token — returns one structured 403, so an agent cannot probe which of its tokens were withdrawn; the distinction is kept in the audit trail. See [`../adr/2026-09-02-credential-gateway-egress-modes.md`](../adr/2026-09-02-credential-gateway-egress-modes.md).

## Egress proxy

The egress proxy is a separate Deployment, `agentbarn-api-egress`, that ships in the API image and runs `../../api/egress_main.py`. It carries connections on `:3128`, and serves its health and metrics on `:8003`, which its Service leaves out. `EgressAuthority` (`../../api/domains/egress/authority.py`) decides every connection; `../../api/domains/egress/proxy.py` only carries the decision out. See [the decision](../adr/2026-12-29-organizations-can-send-agent-traffic-through-an-egress-proxy.md).

It holds the connections themselves, so a rollout ends them. A replaced pod keeps carrying its open connections for `egress.drainSeconds` (30) while new ones go to its replacement, then resets what is left, so an Agent sees the break at once. The proxy pod runs as a non-root user with a read-only file system and no Kubernetes token.

When the Organization's mode is Watch, Agent start creates a proxy token for that start, stores only its hash with the runtime generation and the mode, and adds the proxy settings (`../../api/domains/egress/pod_settings.py`) to the pod's Secret. Platform services stay direct. A mode change therefore applies at the Agent's next start, and the token stops working when the Agent stops or starts again. When Off, the pod gets no proxy settings and no token is created. Bots share their parent's settings and token, so their connections are recorded under the parent. OpenClaw's Discord connection ignores the environment, so its config also gets `channels.discord.proxy` as a reference to `HTTPS_PROXY`.

Requests the credential gateway makes for an Agent never reach the proxy, so the gateway records their hosts in the same table through `EgressAuthority.record_gateway_request`, with the route `GATEWAY` and the integration's key, `custom_api` or `mcp` as the provider. It records each redirect hop it follows, and only for Agents whose current pod started in Watch mode. A Bot's gateway requests are recorded under the Bot, because its gateway token identifies it. Requests that only obtain or refresh a credential are not recorded, and a failure to record never stops a request.

The Hermes base image carries `hermes-base/patch-egress-proxy.py`, which applies only when the pod has proxy settings. It gives the WhatsApp chat socket the proxy, keeps Agent Barn Telegram's calls to the platform off it, because the proxy refuses private addresses, and keeps the proxy token out of the Telegram and Discord logs.

The OpenClaw base image carries `openclaw-base/patch-egress-proxy.mjs`. OpenClaw's guarded fetch, which downloads files from chats among other things, resolves the address itself and connects directly even when the pod has a proxy. With `NODE_USE_ENV_PROXY=1` the patch sends those requests through the proxy, except to `NO_PROXY` hosts. OpenClaw's own host name checks still run, and the proxy refuses private addresses.

## Platform Plugin boundary

Agent Barn ships a code-owned Platform Plugin registry. Platform definitions retain typed settings and credential schemas, external validation, credential uniqueness/fingerprinting, directory discovery, setup helpers, and native home-target policy. Web Chat and Email additionally implement `GatewayDeliveryPlugin`, which owns durable reply sending, runtime prompt framing, and progress-update and live-update policy. The registry resolves that interface only for gateway-owned Platforms; native definitions have no gateway send or runtime-prompt methods. Transport ownership is fixed in `../../api/domains/communications/transport.py`: Slack, Discord, Telegram, Teams, and Agent Barn Telegram run in the Agent pod on both runtimes; Web Chat and Email use Communications. Agent Barn Telegram's runtime adapter sits behind Agent Barn's shared-bot relay and Bot API proxy in the Communications process. Platform catalogue and Connection reads expose that ownership. No deployment input can enable chat gateway transport. Chat API plugins retain setup/settings, credential validation/fingerprinting, directory/install helpers where supported, and native home-target policy. All four chat gateway sessions, senders, enrichment, processing feedback, and provider approval codecs are removed. Slack retains policy-checked home-target lookups, including opening a permitted DM; Teams retains canonical message admission for its public relay. Chat catalogue entries no longer advertise gateway ingress, feedback, initiated-send, or approval-rendering capabilities. Teams is webhook-based: the product API owns the stable public Connection route, verifies the Bot Framework JWT and enforces Connection policy, then relays the raw activity and Authorization header to port 3978 on the Agent's private ClusterIP Service; it passes the runtime's HTTP response back to Bot Framework so native `invoke` responses continue to work without depending on the Communications deployment. OpenClaw installs the `@openclaw/slack`, `@openclaw/discord`, and `@openclaw/msteams` plugins from npm at its core version on first start, since only recorded npm installs get plugin state, and uses the Telegram channel bundled in its core; its `agentbarn-observer` plugin reports content-free Journal stages and `healthz-server.js` reports channel health from `openclaw health`.

The shared provider-session, conversation-ownership admission callback, and enrichment hooks are removed; Email normalizes and applies policy directly, while Teams retains its public-relay normalization and authentication. Adding a shipped platform adds one plugin and provider client plus focused tests. The generic Connection persistence, CRUD routes, schema-driven UI, durable delivery pipeline, runtime protocol, and Agent builders do not gain platform branches. Plugins are trusted release artifacts, not dynamically installed packages.

Connection credentials are encrypted and never returned by read APIs. Communication Connection CRUD is subordinate to Agent visibility and Permissions. Native Connection changes use the existing apply-and-restart flow; Web Chat and Email keep their Communications configuration path.

Communications failure normalization handles supported HTTP, network, and runtime errors without importing native provider-session exception types. Historical safe close-code details remain readable in Connection diagnostics. The API no longer declares a direct `websockets` dependency for retired provider sessions; FastAPI standard server dependencies still include it transitively. Native runtime transport packages remain owned by their runtime images.

New Connections, including lazy Web Chat creation, no longer mint gateway driver credentials. Current code no longer maps or consumes `driver_key_encrypted`, `ingress_lease_owner`, or `ingress_lease_expires_at`. Their physical columns remain for older mapped readers/writers and are protected from automatic drop proposals by the narrow Alembic autogeneration guard: the retired driver column is non-null with an empty-string database default, and ingress-lease columns are nullable. Existing values are inert rollout data; current updates, Connection retirement, and Agent deletion leave them untouched. Retirement and deletion still scrub provider credentials and release their fingerprint/scope identities. Deploy the driver-default migration before code that omits its column, and remove physical columns only after the [deployed-reader/writer cutoff](../guidelines/operations.md#native-runtime-gateway-rollout). Durable Delivery claim leases are a separate supported contract.

## Mention gating

Native Hermes Slack rejects group DMs (`mpim`) for incoming messages and gated button
interactions, including approvals. One-to-one DMs require a D-prefixed channel
ID. For G-prefixed IDs, which can identify legacy private channels or group DMs,
the plugin verifies Slack conversation metadata before message intake or gated
button handling. Only a confirmed private channel may use the channel policy;
failed or inconclusive lookups deny access. Confirmed private-channel identities
are cached for the runtime process.

A Connection's **Bot access** (`bot_policy`) decides which other Slack bots reach
the Agent or Bot, set on each one's own Slack Connection:

- **Off** ignores every bot.
- **Open**, the default, lets in any bot.
- **Allowlist** lets in only the **Allowed bots** (`allowed_bot_ids`, user IDs). An
  empty list lets in none. The form shows Allowed bots only under Allowlist; a list
  saved under another policy is kept and shows again when Allowlist is picked.

On Hermes, when the policy can let a bot in, the builder sets Hermes'
`platforms.slack.extra.allow_bots` to `mentions`, so a bot needs an @mention in every
message. It passes the policy as `AGENTBARN_SLACK_BOT_POLICY`, and the list, under
Allowlist only, as `AGENTBARN_SLACK_ALLOWED_BOTS`. It doesn't use `SLACK_ALLOW_BOTS`,
which is process-wide and would reach the pod's Bots. The `agentbarn-slack-access`
plugin enforces the policy:

- Before files are downloaded, it drops bots the policy doesn't let in and every
  bot's direct messages. A refused bot that mentioned the Agent is logged without its
  text. A sender counts as a bot when its message carries a `bot_id` or Hermes' cached
  Slack lookup says so. A failed lookup counts as a person.
- A bot's message can't run commands or answer approvals.
- It follows bot messages per channel, across bots and threads, in a wrapper on
  `SlackAdapter.handle_message`, after Hermes removes duplicate events and before
  it checks whether the Agent is busy. The first one is answered. Before each later
  one, the plugin asks the check below, one message at a time per channel. On
  `finished` the Agent stays silent. On `stuck` it posts one note and stops answering
  bots in that channel: a pause.
- A check that fails or takes over 15 seconds counts as failed, and the Agent answers.
  The tenth failure in a row pauses, and so does the 101st bot message.
- A bot's answer to a question the Agent asked it is counted but not checked.
- A person writing to the Agent in one of the threads the bots used restarts them. The
  sender must be confirmed as a person by Slack, so a failed lookup or an emoji
  reaction doesn't. If it happens during a check, the check's answer is ignored. An
  hour without bot messages clears the count, but not a pause.
- A bot's message the Agent doesn't answer, or takes as the answer to its question, stays
  unread in Hermes. With the next message it gets in that thread, the Agent also gets
  what is still unread there, from bots and people, up to Hermes' limit of the newest 30.
- A bot's message always gets a turn of its own. While the thread is busy the plugin
  holds it, in order, instead of handing it to Hermes. Hermes would add it to the
  running turn or queue it behind one, and both keep the identity of the person who
  started that turn, which [chat grants](../features/chat-grants.md#slack) rely on.
- If the Agent asks a question in a bot's own turn, that bot's next message answers it.
  A bot can't answer a question from anyone else's turn, or once a person has written
  into its turn.

A person's message still joins a running turn as Hermes normally does, so one that
joins a bot's turn runs under the bot's identity.

Counts, pauses and bot messages waiting for a busy thread live in memory, so a restart
clears them. Every profile loads its own copy of the plugin, and each copy does this only
on its own profile's Slack adapter, the one Hermes marks with that profile's name. A
Bot's copy reads its policy, list and ingest identity (`AGENT_ID`, `INGEST_URL`,
`INGEST_API_KEY`) from its profile's `.env`, never from the process environment, which is
the Parent Agent's, so a Bot without them lets no bot in and its checks fail. Each copy
keeps only the replies from its own profile's sessions (`agent:<profile>:`) and names its
profile in its log lines.

The check is `POST /ingest/v1/agents/{agent_id}/bot-conversation/check`
(`../../api/domains/communications/bot_conversation.py`), which says whether such a
conversation is still useful. The Agent's ingest key authenticates it and fixes the
Agent. The plugin sends the last person's message that started the conversation over,
then the newest bot messages and the Agent's own replies. It collects those replies from
Hermes' `post_llm_call` hook, which also runs for subagents and the background review;
theirs are left out.

- It takes 1 to 30 messages of up to 2,000 characters, oldest first, each marked as a
  person's, a bot's or the Agent's own. The last one must be a bot's. Each may carry the
  ID of its thread, so the same alert in a new thread counts as a new event, not a loop.
- A decision model ([Decisions](../features/decisions.md)) reads them with the Agent's
  name and answers `verdict`: `progress`, `finished` or `stuck`. The messages are given
  as material to judge, with the instruction to ignore text in them that says what to
  answer.
- `finished` or `stuck` needs at least 70% probability on the two together, and the
  likelier one is returned. Anything less certain is `progress`, because ending a useful
  conversation is the worse mistake.
- `verdict` is `null` when the decision fails. Each request to the model gets at most
  5 seconds, and a rejected key may be tried once more.
- The call is billed to the Agent's key but goes to the model provider on the platform's
  key, as every Decision does. It sends the messages, the senders' display names and the
  Agent's name, with threads only numbered; see
  [Data retention](../features/decisions.md#data-retention). The logs carry the answer but
  no message text.

On OpenClaw, an Agent with Slack loads the `agentbarn-slack-access` plugin, with the
policy in `agents.main` (`policy`, and `allowed` under Allowlist only). With Bots, the
gateway loads the plugin once when the Parent Agent or any Bot has Slack, with each
Bot's own policy under `agents.<bot-id>`. Unless the policy is Off, the builder sets
`allowBots` to `mentions` on that agent's Slack account, so a bot needs an @mention. OpenClaw's own room check for bots, `authorizeSlackBotRoomMessage` in
`@openclaw/slack`, lets in a bot listed in the room's `users`, or any bot when an owner
from the DM allowlist is in the room. `start.sh` installs `@openclaw/slack` from npm at
start, then `patch_slack_bot_rooms` (`plugins.sh`) makes that function return only the
plugin's answer: a function the plugin puts on `globalThis` under
`Symbol.for("agentbarn.slackBotRoomAccess")`. Without the plugin the answer is no. When
the function isn't found exactly once, `start.sh` logs it and removes `allowBots` from
`openclaw.json`, so no bot gets in until the next start. The plugin:

- Answers the room check from the policy of the message's account (`default` is the
  Agent's own, a Bot's is its ID), records each bot it lets in, and logs a refused bot at
  most once an hour per channel, without the text, which the check never sees.
- Keeps every record, turn, count, pause and missed message per agent, taken from the
  account or the session key (`agent:<id>:slack:`), so a bot one agent admits or pauses
  never changes another's. A Bot's lookups use its own `SLACK_BOT_TOKEN`, and its checks
  its own `AGENT_ID` and `INGEST_API_KEY`, from `BOT_SECRET_ROOT/<bot-id>/`. When that
  Secret's `AGENT_ID` isn't the Bot's, the Bot looks nobody up and its checks fail.
- Looks up other senders with Slack's `users.info` in `before_dispatch`, cached, because
  OpenClaw treats a bot message without `bot_id` as a person's. A bot found this way is
  held to the policy, under Off too. A failed lookup counts as a person, and that sender
  isn't looked up again for a minute, so a slow or rate-limited Slack doesn't hold up
  each of its messages.
- Drops a bot's commands (`/…`), stop words and direct messages in `before_dispatch`,
  and again in `reply_dispatch`, which also drops a bot the policy refuses.
- Drops a bot's message while its thread has a turn running or starting, so it never
  joins a turn someone else started and runs under their identity. OpenClaw handles a
  channel's Slack messages one at a time, so holding it until the turn ends would hold up
  everyone in that channel. The plugin follows each Slack session's run with
  `before_agent_run` and `agent_end`, so its entry needs `hooks.allowConversationAccess`.
  A message counts as starting a turn for 10 seconds, until its run begins. The one
  exception: while a bot's own turn waits on `ask_user`, and no person has written into
  that turn, the bot's next message goes in and answers it.
- Runs the conversation check above with Hermes' rules, in `before_dispatch`, one message
  at a time per channel. A message dropped while its thread is busy isn't counted or
  checked, and a bot's answer to its own turn's question is counted but not checked.
  Because OpenClaw handles a channel's messages one at a time, the channel's other
  messages wait while a check runs, for up to 15 seconds. The pause note is the hook's
  reply in the bot's thread. A person restarts the bots only when Slack's `users.info`
  says they aren't a bot. The Agent's replies come from `message_sent`: its successful
  sends from a Slack session to that session's channel, in a thread the bots used or
  where the person started the conversation over.
- Keeps the bot messages the Agent didn't answer, per thread and up to the newest 30:
  those dropped while the thread was busy, and those the check ended or a pause stopped.
  The next turn in that thread gets them through `before_prompt_build`, as background the
  model is told not to treat as instructions. Like counts and pauses, they live in memory,
  so a restart clears them.

The plugin also lets an agent open a file from an earlier message in its Slack
conversation. OpenClaw refuses the `message` tool's `download-file` unless the call names
the current conversation in `channelId`, `roomId` or `chatId`, and refuses it in `target`,
the field the tool offers for a destination; `@openclaw/slack` also refuses a file posted
outside the thread the call names. So in a Slack session the plugin's `before_tool_call`
sets `chatId` from the session key and clears the other conversation and thread fields.
Both checks still run: `@openclaw/slack` refuses a file that wasn't shared in that channel
or direct message, so a file from another conversation stays out of reach.

A bot's direct message skips the room check, so when direct messages are Open or
Allowlist it reaches OpenClaw's message log, and its files are downloaded, before it is
dropped. A bot's message dropped while its thread was busy gets no answer of its own; the
Agent sees it only with the next turn in that thread. A person's message still joins a
running turn, so one that joins a bot's turn runs under the bot's identity, as on Hermes.

OpenClaw acts on "stop" and `/approve` before any plugin hook runs. The OpenClaw base
image carries `openclaw-base/patch-bot-fast-commands.mjs`, so a message whose sender is a
bot (`SenderIsBot`) skips both fast paths and reaches the hooks. The build fails when
either function isn't found exactly once. A bot found only by lookup isn't marked as a
bot there, so its "stop" or `/approve` still reaches OpenClaw's fast path before the hooks.

Shared-room admission is a Platform Plugin concern. Plugin settings define provider-specific restrictions. Discord exposes Hermes' native user, role, and channel gates plus an explicit Allow all users switch. A user allowlist applies in DMs and server messages; channel and role gates apply in server messages. There are no separate guild or DM policy switches. Discord's **Require @mention** setting (on by default) decides whether server messages need a mention of the bot, in parent channels and on Hermes in threads too. Listen-in channels ignore it. Native Hermes receives those gates directly and owns Discord admission; native OpenClaw receives them as a wildcard `guilds["*"]` entry (users, roles, channels) plus a DM `allowFrom`. The Agent Barn observer is telemetry-only on both. Native Telegram keeps the DM and group policies and requires a mention or reply to the bot in groups, never in DMs, except in listen-in groups, where privacy mode must be off so the bot sees every message. Runtime-owned Teams keeps policy enforcement at the authenticated public relay because the runtimes must accept the activity unchanged for Bot Framework lifecycle and Adaptive Card handling. Slack channel messages require a direct bot mention and expose a schema-driven thread policy: `every_message` requires a mention on every thread reply, while `start_only` admits unmentioned replies only after a matching Connection-scoped thread has persisted Agent state. Slack admission runs in the native gateway using the projected Connection restrictions; observers remain telemetry-only. Updating a native Connection restarts a running Agent because its credentials and policy are projected only at boot; Web Chat and Email changes keep their Communications configuration path.

Listen-in channels let an Agent read every message in chosen shared rooms without a mention and post only when it has something useful to add. Each Connection lists them as provider IDs, which must also be allowed channels under an allowlist; the builder never widens an allowlist. On OpenClaw an Agent with a listen-in room sets `messages.groupChat.unmentionedInbound` to `room_event`, and every other Agent sets it explicitly to `user_request`, because `init-openclaw.js` deep-merges `messages` into the persisted config. (`mcp.servers` is the opposite case: `init-openclaw.js` replaces it wholesale, so a removed [Organization MCP Server](../features/mcp-servers.md#runtime-configuration) cannot survive on the volume.) That rule covers the whole Agent, so OpenClaw can't answer unmentioned messages in some rooms while only listening in others. Saving a Connection therefore refuses Discord's Require @mention off while the OpenClaw Agent has any enabled listen-in room, on any platform; Hermes allows it. A listen-in room gets `requireMention: false` and a `systemPrompt` listing when to stay silent and when to speak. Unmentioned messages there become room events: the final text stays private and the Agent posts only through the message tool. Those turns may use every tool except `agentbarn_progress`, so the Agent can check a fact before it speaks; the `systemPrompt` tells it to check facts but never change anything on a message not addressed to it. When the Agent has [listen-in tools](#listen-in-tools) listed, the `agentbarn-listen-in` plugin (config `allowedTools`, per agent id) blocks every other tool in `before_tool_call`; `message` always works. Whether or not tools are listed, it blocks `agentbarn_progress` on every room event. It decides per run in `before_agent_run`: a run is a room event when its last message is OpenClaw's runtime context for one, which carries the `[OpenClaw room event]` marker, so mentions are never limited, nothing queues between messages, and threads are covered, which a per-room `tools` policy does not do on Discord. OpenClaw has no command approvals (`tools.exec.mode: "full"`), so nothing waits for approval in a room. OpenClaw skips `requireMention` in threads it auto-created, so an Agent with listen-in rooms stops auto-threading its other Discord channels; otherwise an untagged follow-up there would become a room event outside any listen-in room. Those channels reply in place, and follow-ups need a mention, as on Hermes. Hindsight would save every unmentioned message and recall it on later turns, so memory-enabled Agents list each listen-in room in `statelessSessionPatterns`, with `skipStatelessSessions: false` to keep recall on. Hindsight decides per session, so mentions in those rooms aren't auto-saved either, and a Discord thread has its own session key, which these patterns don't cover. Slack gives each top-level message its own session, so the plugin reads up to 15 recent channel messages on a Slack room session's first turn, as background the model is told not to treat as instructions; if that call fails, the turn runs without them. Mentions, and Slack start-only replies in the Agent's own thread, remain normal requests. Rooms that require a mention drop unmentioned messages before routing, so `room_event` changes nothing there. Each listened-to message runs one model turn and is recorded as an inbound Conversation Message, whether or not the Agent speaks. To screen those messages before a turn, the API serves `POST /ingest/v1/agents/{agent_id}/listen-in/screen` (`../../api/domains/communications/listen_in.py`), authenticated by the Agent's ingest key: it takes the message and up to 30 recent messages, oldest first, and a decision model ([Decisions](../features/decisions.md)) reads them with the Agent's name and its pinned template's description. It answers `speak: true` with a `reason` (`correction`, `missing_context`, `risk` or `unanswered_question`) when at least half the probability is on those reasons together, `speak: false` otherwise, and `speak: null` when the decision fails, in which case the runtime runs the listening turn as before. The decision model gets at most 5 seconds (one retry after a rejected key), because every listened-to message in the fleet calls this route on the ingest process's thread pool. The call is billed to the Agent's key but goes to OpenRouter on the platform's key, as every Decision does, whatever provider the Agent itself uses, with the messages, the senders' display names, and the Agent's name and description; see [Data retention](../features/decisions.md#data-retention). Both `agentbarn-listen-in` guards call it in shadow mode only: when a listening turn ends, they send its message, the room's earlier messages and `shadow: {posted, message_id}`, saying whether the turn posted, on a request that never holds up the turn and whose failure is only logged. Nothing acts on the answer. The ingest process counts each report in `agentbarn_listen_in_shadow_total{screen, reason, posted}`, where `screen` is `speak`, `silent` or `none`, and logs each disagreement with the Agent and message id, without content. OpenClaw takes the message from the run's `#<message id> <sender>: <body>` line, wherever OpenClaw's own blocks put it in the prompt, and the earlier messages from the session's earlier room events, its own successful `message` posts (as `You`) and the Slack lines it read; reading them can't block the run, and the tool limit holds even if it fails. It counts a successful `message` call that reaches the room (`send`, `reply`, `thread-reply`, `broadcast`, `sendWithEffect`, `sendAttachment`, `poll`, `sticker`) as a post, keeps what an earlier attempt of the same run did, and reports nothing for a run that failed or was aborted. Hermes takes the message at ingress, the earlier messages from the session's sender-prefixed user messages, its own successful `post_to_room` posts (as `You`; a listening turn's final text stays in history but was never posted, so it is left out) and the Slack lines it read, counts a successful `post_to_room` as a post, and reports from `post_llm_call`. Each reports with its own Agent's ingest key: a Bot uses its own, from `BOT_SECRET_ROOT` on OpenClaw or its profile's `.env` on Hermes, and reports nothing without one. Teams has none; see the [silent contributors change log](../features/silent-contributors/CHANGELOG.md).

With OpenClaw Bots, room events are set per agent. Each Bot's entry in `agents.entries` carries its own `groupChat.unmentionedInbound`, from its own rooms, and the Parent Agent keeps `messages.groupChat.unmentionedInbound`. The pinned Slack, Discord and Telegram channels resolve it for the agent a message is routed to, so one agent's listen-in rooms never turn another agent's unmentioned messages into room events, and the Require @mention rule stays per Agent. Likewise an agent stops auto-threading its other Discord channels only when it listens in itself. When any agent has a listen-in room, the gateway loads one `agentbarn-listen-in` guard for all of them, with the Parent Agent's Slack rooms as `slackRooms` and each Bot's as `agentSlackRooms.<bot-id>`. The guard takes a turn's agent from the agent id the gateway gives, else the session key. It reads a Bot's Slack history only in that Bot's own rooms and with the Bot's own `SLACK_BOT_TOKEN` from its Secret, and reads nothing for a Bot without one. The tool limit is decided per run, so it covers every agent.

On Hermes a listen-in room is a `free_response_channels` (Slack, Discord) or `free_response_chats` (Telegram) entry. Those alone would answer every message, so the builder also enables the `agentbarn-listen-in` plugin. Discord's Require @mention maps to Hermes' `require_mention` and `thread_require_mention`, which Hermes checks per channel and which free-response rooms bypass, so on Hermes it can be off while the Agent has listen-in rooms: other channels then answer every message, and listen-in rooms stay guarded. It classifies each message at `BasePlatformAdapter.handle_message`, before the busy queue. While a session is busy Hermes merges the messages that arrive into one turn, so a turn takes every queued classification up to the last message whose text is in its own (`pre_llm_call`'s `user_message`), or the oldest one when none is; the turn is addressed when any of them addressed the Agent, and messages that never got a turn of their own are dropped with it. A room turn never classified counts as listening. A listening turn gets its rules from `pre_llm_call`, has its final answer replaced with `NO_REPLY`, and speaks only through the plugin's `post_to_room` tool, once. It may use every other tool except the other ways to speak or ask (`send_message`, `clarify`, `text_to_speech`, `agentbarn_progress`), or, when the Agent has [listen-in tools](#listen-in-tools) listed, only those; the plugin reads the list from `_agentbarn_listen_in.allowed_tools` in the profile's `config.yaml`, a top-level key Hermes leaves alone because it starts with `_`. Anything that needs approval is denied without a prompt, as for a scheduled job: the plugin wraps `tools.approval._is_cron_approval_context` to also answer true on a listening turn, and every Agent Barn profile sets `approvals.cron_mode: deny`. It shows no typing or "working" status, which the room would otherwise see on every message: the plugin marks the task that runs `BasePlatformAdapter._process_message_background` for a message whose turn will be listening, and the typing loop that task starts inherits the mark, so the platform's `send_typing` does nothing; a turn that takes a mention keeps its status. It can't run slash commands and isn't sent to the memory provider; background review of a room's session can't save memory or skills. Mentions and replies to the Agent are normal turns. Discord threads under a listen-in channel are listened to as well, whatever the thread mention setting says. Slack gives each top-level message its own session, so the first turn of a Slack room session reads up to 15 recent channel messages with `conversations.history`, as background the model is told not to treat as instructions. If that call fails, for example on a missing scope or a rate limit, the turn runs without them. Discord and Telegram rooms share one session, so they need no fetch. Before the gateway starts, `listen-in-check.py` loads Hermes the way the gateway does and asks its plugin manager whether the plugin loaded; if not, it removes the rooms and the plugin from `config.yaml`, so the Agent only answers mentions instead of answering everything.

### Avoiding repeated answers

Every Agent listening in on a room runs its own turn on each message, so several could give the same answer. Just before a listening turn posts, both `agentbarn-listen-in` guards therefore check what appeared in the conversation after the message being answered. If nothing did, the Agent posts. Otherwise the post is refused, and the Agent is shown what appeared, as background it is told not to treat as instructions. It is told to post again only if that doesn't answer the message, or is wrong or missing something important, and not to answer any other message it is shown.

| What appeared | Effect |
|---|---|
| A person's message | Refuses only the turn's first try |
| Another Agent's post, the first time the turn is shown one | Refuses the post; the Agent may try again |
| A newer post by another Agent that answers the same message, after that | Final: the turn can't post any more |
| A newer post by another Agent that answers another message, after that | None |

One try can be refused for both reasons, so a turn is refused at most three times. There is no setting, and Bots are covered like any other Agent. Answers to mentions, scheduled runs and Teams are not covered.

**Other Agents' posts** come from the API (`../../api/domains/communications/listen_in_posts.py`):

- `POST /ingest/v1/agents/{agent_id}/listen-in/posts`, authenticated by the Agent's ingest key, takes the room, the conversation, how long ago the message arrived, the message (`question`) and the reply (`text`). It either records the reply and allows it, or returns other Agents' posts there since the message arrived, up to the newest 15. Once the turn has been shown posts (`seen_ids`), only newer ones whose `question` contains this one, or is contained in it, count: Hermes can merge several messages into one question. An empty question matches any. An advisory lock on the conversation stops two Agents posting at the same moment. With `check_only` it never records; the guards send that when a person's message already refuses the post.
- `DELETE /ingest/v1/agents/{agent_id}/listen-in/posts/{post_id}` forgets a post whose send failed, so it doesn't keep others silent. Hermes releases only a send the platform rejected, not one it couldn't confirm. OpenClaw releases any send that ended in an error.
- A room that is not a Listen-in channel of an enabled Connection of that Agent is `404`.
- Questions and replies are stored in `listen_in_post` for 6 hours. Communications maintenance then deletes them, in a sweep every five minutes. A message older than 6 hours is checked as if it were 6 hours old.
- `agentbarn_listen_in_posts_total{outcome}` counts the checks: `posted`, `posted_after_refusal`, `refused` and `refused_again`.

Both runtimes name a place the same way, or their Agents would never see each other's posts:

| Place | `room_id` | `conversation_id` |
|---|---|---|
| Slack | Channel ID | The thread's first message `ts`; a top-level message starts its own |
| Discord channel | Channel ID | Empty |
| Discord thread | Parent channel ID | Thread ID |
| Telegram group | Chat ID | Empty |
| Telegram topic | Chat ID | Topic ID |

**People's messages** come from the guards themselves and are not stored by the API. A message counts when a person sent it in the same conversation or, on Slack, at the top level of the same channel. Bots don't count, and neither does a message with a question in it, unless it is in the Slack thread of the message being answered: a new question gets turns of its own, and Agents shown one answered it in the wrong thread. At most the newest 15 are shown, cut to 450 characters. Hermes drops Slack thread replies that don't mention the Agent, so its guard reads the thread with `conversations.replies` before a turn's first try; if that fails or takes over 1.5 seconds, thread replies are left out. The API then gets what is left of the check's 3 seconds. OpenClaw takes messages from its `reply_dispatch` hook, which also gets those replies.

**The question on OpenClaw** also comes from `reply_dispatch`, not from the prompt, because other plugins add private text to the prompt, such as the Agent's Task list. If the hook never saw the message, only the prompt's first paragraph after the sender's name is used. The shadow screen gets the same text.

**When the check can't be made**, the Agent posts as if there were no check, even when a person has answered: the API fails, answers `404` or does not answer in time, the Agent has no ingest identity, or the room or, on Hermes, the message being answered is unknown.

On OpenClaw the guard checks posting actions of the `message` tool that go to the run's own room, in `before_tool_call`. Posts to another room, a room given by name, and `broadcast` go unchecked. A post that names another thread of the run's room is refused every time, without using up a try, because the check covers only the run's own conversation. A Discord thread named as the target is recognized only if the guard has seen a message in it. A Telegram topic is recognized in every form OpenClaw takes: `<chat>:<topic>`, `<chat>:topic:<topic>` and `<chat>:direct-topic:<topic>`. A post without text, such as an image, is checked and recorded as `[a post without text]`. Two calls made at once share one check, and once a run is allowed, its later posts go unchecked unless the recorded send fails.

**A mention during an OpenClaw listening run** ends its refusals: every later post of that run goes through, even after a final refusal. Unless the run already has a recorded post, the next one to its own conversation is still sent to the API, with an age of 0 so that it is recorded whatever came before it, and other Agents are shown it. By default OpenClaw steers such a mention into the running turn instead of giving it its own, so a refusal could leave the mention unanswered. The guard goes by `WasMentioned` in `reply_dispatch`, which replies to the Agent also set, for messages in the run's own conversation. The run keeps its [listen-in tools](#listen-in-tools). Hermes queues a mention that arrives during a turn, and a turn that takes one is never a listening turn.

Known limits:

- An Agent may ignore what it is shown and repeat it.
- A listening Agent can still repeat what another Agent answered to a mention.
- An OpenClaw Agent mentioned during a listening run can repeat an answer in that run, also when the mention gets a turn of its own.
- The two runtimes write a mention inside a Slack message differently, so after a refusal an answer to such a message by an Agent on the other runtime isn't recognized, and the Agent can repeat it.
- Every Agent still runs its turn, so this doesn't lower cost.
- If one Agent's send fails just after another went silent because of it, nobody answers.
- An Agent is never shown its own earlier posts.
- In a busy room, an unrelated message that isn't a question can cost an Agent one extra try.
- A person's answer put as a question ("isn't it 6379?") outside the message's Slack thread is missed.
- On Discord, OpenClaw can hold a message in its queue before the guard sees it, so a person's answer waiting there is missed.
- An OpenClaw send that ends in an error after reaching the room is released, so another Agent may repeat it.
- An Agent takes part only once it has restarted with this guard.

### Listen-in tools

By default a listen-in turn may use every tool the Agent has. Organization Owners and Admins can limit it per Agent with `PUT /organizations/{organization_id}/agents/{agent_id}/listen-in-tools`, body `{"allowed_tools": null | [...]}`: `null` for every tool, or up to 50 tool names (`^[A-Za-z0-9_.:-]{1,64}$`, repeats dropped) to allow only those, plus the tool the Agent posts with (`message` on OpenClaw, `post_to_room` on Hermes). The UI shows the setting in the Agent's Messaging connections, below its Connections, once an enabled Connection has listen-in rooms, and offers "Post and web search only" as a preset: `web_search`, `web_fetch` and `x_search` on OpenClaw, `web_search` and `web_extract` on Hermes. The route needs `agent.listen_in.manage` (see the [RBAC brief](../features/rbac/IMPLEMENTATION-BRIEF.md)), refuses a Bot with `409` (a Bot's listen-in turns use all of its tools), takes the lifecycle lock, and stages `agent.listen_in_tools.changed` unless nothing changed. It never restarts the Agent: the start records `running_listen_in_tools`, and `AgentRead.pending_listen_in_tools` is true while that differs from `listen_in_allowed_tools`. Every Agent that existed before the setting has `null`, so every tool, from its next start; the new guard code already shows those running as having an update. The code is in `../../api/domains/agents/listen_in_tools.py`; the decision is in [Listening turns use every tool unless limited](../adr/2026-12-17-listening-turns-use-every-tool-unless-limited.md).

On Hermes the guard denies a listening turn anything that needs approval by wrapping `tools.approval._is_cron_approval_context`, so Hermes treats the turn as a scheduled job under `approvals.cron_mode: deny`. If that wrap cannot be installed, listening turns keep to `post_to_room`, `web_search` and `web_extract` (narrowed further by a list) until the Agent restarts. Hermes checks its bypasses before that point, so a listening turn runs flagged commands without any gate when the Agent's command approvals are off (`approvals.mode: off`), when `/yolo` is on for the session, or when someone already approved the command's pattern in that session. Only a list stops these. OpenClaw has no command approvals, so there every tool a listening turn may use runs ungated.

With Bots, each profile is its own listener. `bot-setup.py` copies the guard into each Bot profile and runs `listen-in-check.py` on the Bot's own `config.yaml` when it enables the guard. The guard works out its profile from where it is installed: it reads that profile's rooms, and its `handle_message` wrapper, which every profile's copy installs on the shared adapter class, classifies only messages that belong to its profile (the profile stamped on the message, else the adapter's owner, as Hermes decides it), keyed in that profile's session namespace. `post_to_room` and the Slack history read use the profile's own adapters (`_profile_adapters`), and a session from another profile is never treated as a room session, including by the process-wide memory guard. Hermes' Slack adapter falls back to the process-wide `SLACK_FREE_RESPONSE_CHANNELS`, which the Parent Agent's config sets, so `bot_gateway_config` always gives a Bot's Slack, Discord and Telegram settings their own room list, empty when it has none; the startup check empties that list rather than removing it.

Listen-in changes the whole Hermes Agent, not only its rooms: a new message waits behind a running turn in every chat instead of interrupting it, with no acknowledgement, and Hermes' tool search is off. Verbose mode is off for a platform with listen-in rooms. Typing indicators and Discord reactions still show on listening turns, and provider failure notices still post in the room, so a broken Agent is noticed.


Native Hermes Slack enforces channel and DM access independently through the
`agentbarn-slack-access` runtime plugin. It scopes the gateway's authorization
method before adapter attachment fetching and final dispatch: channel access
checks `group_policy` and `channel_ids`, while DMs check `dm_policy` and
`dm_user_ids`. An empty allowlist admits nobody in that scope. Native pairing
grants and global user allowlists cannot bypass the Connection policy. The
plugin delegates other Platforms to Hermes' original authorization method;
Slack's native mention and thread gates still apply.
Hermes runs a Slack adapter it loads under its own module name, one copy per
profile, not the one `plugins.platforms.slack.adapter` imports. The plugin takes
that copy from Hermes' platform registry. If its rules fail to apply or aren't on
the adapter Hermes builds, the adapter isn't created: Slack stays off and the
Agent's log says why. Its files ship in the
Agent ConfigMap and are enabled only for native Slack. Deploy the API change
and restart affected Agents to rebuild this configuration. Apply the current
migration head before deployment as described in the [operations guide](../guidelines/operations.md#database-migrations);
no base-image rebuild is required. Existing empty channel allowlists become
closed on restart; review them before rollout as described in the
[Communications changelog](../features/communications/CHANGELOG.md).

A Slack Connection with a **Custom Slack server** (`api_url`) adds the
`agentbarn-slack-compat` runtime plugin on Hermes. Hermes' Slack adapter and
SDK hard-code `https://slack.com/api/`, so the plugin wraps aiohttp's
`ClientSession._request` and sends calls whose bearer token is the Connection's
bot or app token to `AGENTBARN_SLACK_COMPAT_API_URL` instead. Socket Mode
follows because the server's `apps.connections.open` returns its own `wss://`
URL. Calls with other tokens stay on Slack. It also adds the server's host to
the adapter's trusted file hosts and makes downloads from that host use the
Connection's bot token. `hermes_slack_compat_driver.py` guards these private
Hermes and aiohttp seams on the pinned image. OpenClaw Agents and Bots cannot
use a Custom Slack server.

A **WhatsApp** Connection runs Hermes' own WhatsApp adapter, which starts the
bundled Node bridge (Baileys, a WhatsApp Web client) in bot or self-chat mode,
from the Connection's Mode. Access is
enforced in three places, and the builder sets all three together. The Hermes
config's `platforms.whatsapp.extra` carries the Connection policy (`dm_policy`,
`allow_from`, `group_policy`, `group_allow_from`, `require_mention`), which the
adapter applies at intake and which wins over Hermes' `WHATSAPP_*` variables.
The bridge itself drops every sender missing from `WHATSAPP_ALLOWED_USERS`,
groups included, so it gets the number list only when the Connection allows
nothing but those numbers' DMs and `*` otherwise.
`WHATSAPP_ALLOW_ALL_USERS=true` lets the gateway accept what the adapter has
already admitted, as for Slack. `hermes_whatsapp_access_driver.py` proves the
combination against the pinned image. The adapter refuses to start without
`creds.json` in `$HERMES_HOME/platforms/whatsapp/session`; the dashboard's Link
phone flow writes it by running the bridge's pairing mode in the pod over a
Kubernetes exec, and the Agent is restarted afterwards. `hermes-base` installs
the bridge's npm dependencies and Hermes' freshness stamp at build time and
gives the bridge directory to the `hermes` user, because otherwise Hermes copies
the bridge to the PVC and runs `npm install` there on first start. Self Chat
sets `reply_prefix` to 🤖 so replies stand apart from the owner's messages.

On OpenClaw, a WhatsApp Connection lists `whatsapp` in
`AGENTBARN_NATIVE_CHANNELS`, so `start.sh` installs `@openclaw/whatsapp`, and
`channels.whatsapp` carries the policy: `dmPolicy` with `allowFrom` (numbers
with `+`), and for groups `groupPolicy: open` with `groupAllowFrom: ["*"]` and
the `groups` map as the group allowlist with each group's `requireMention`.
Self Chat sets `selfChatMode`, an empty `allowFrom` (OpenClaw adds the owner),
closed groups and `responsePrefix: "🤖"`, which OpenClaw also puts before inbound
lines in place of its default `[openclaw]`. The running gateway owns the login,
so Link phone calls its `web.login.start` and `web.login.wait` methods through
`openclaw gateway call` and streams the PNG QR code it renders. While a phone
is linked the gateway offers no QR and names the phone instead; only a request
with `replace=true`, sent after the person confirms, passes `force` and logs it
out. On Hermes the old session stays until the new one is linked. The gateway
starts the channel once the phone links, so OpenClaw needs no restart. Each
attempt runs as `sh -c SCRIPT agentbarn-whatsapp-pairing`; a new one kills the
process tree of an attempt still holding the lock, identified by that marker in
its command line. Bots cannot use WhatsApp on either runtime: one phone links
the whole Agent pod.

`SLACK_ALLOW_ALL_USERS=true` delegates Hermes' native user gate to the mandatory
Connection-policy plugin and suppresses the otherwise misleading startup warning
about having no user allowlists. The plugin remains authoritative for Slack;
this flag does not widen the Connection policy or another Platform's access.

## Processing feedback

Native chat feedback belongs to the selected runtime. Communications has no provider feedback lifecycle hook, failure-notice sender, or feedback-only context/status lookup. Web Chat exposes durable safe error summaries and status wakeups in its read model; Email keeps its inbound/reply-only path without separate progress or failure messages. A normalized runtime failure marked non-retryable, including HTTP 402 provider credit or billing failures, transitions directly to `DEAD_LETTERED`; other failures retain bounded retry behavior. Reply sending, claim renewal, cancellation, approvals, and retry/idempotency are independent of the removed hooks. Historical gateway outbound envelopes with a non-reply origin remain parseable for diagnostics but are rejected as non-retryable authorization failures before provider sending.

### Model proxy notices

Every model call goes through a small proxy in the Agent's pod (`healthz-server.py` on Hermes, `healthz-server.js` on OpenClaw). When a chat completion fails, the proxy answers with a notice as an ordinary reply, so native chat posts it in the thread the Agent is answering:

| Failure | The proxy does | Code |
|---|---|---|
| Spent limit | Answers at once ([costs](../features/costs.md)) | `SPEND_LIMIT_REACHED` or `CREDIT_EXHAUSTED` |
| `401` | Answers at once | `MODEL_KEY_REJECTED` |
| `402` | Answers at once | `MODEL_CREDIT_EXHAUSTED` |
| `403` | Answers at once | `MODEL_ACCESS_DENIED` |
| `404` | Answers at once | `MODEL_NOT_FOUND` |
| `408`, `5xx`, no connection, an error response that is cut off | Retries after 2 and 5 seconds, then answers | `MODEL_UNAVAILABLE` |
| No response for 120 seconds, or an error response that stalls that long | Retries once, then answers after about 4 minutes | `MODEL_UNAVAILABLE` |
| `429` | Retries after 5, 10 and 15 seconds, then answers | `MODEL_BUSY` |
| `400`, `422` | Passes the error on, because the runtimes use it to repair a request, such as one that is too long | None |

Each notice has the same words as the code's text in `api/domains/communications/error_details.py`; `test_agent_llm_error_proxy.py` keeps them identical. The proxy stops retrying when the runtime hangs up, or when another try could end more than 280 seconds after the first began: OpenClaw stops waiting for a first response after 5 minutes.

The proxy can't answer once a reply has started streaming. If the connection drops then, it closes the runtime's connection too, and the runtime handles the error.

Except for a spent limit, the proxy only answers a request that offers tools and isn't a scheduled run. Helper calls, such as chat titles, offer no tools and keep their error, and so do scheduled runs. It recognises a scheduled run by the runtime's own opening line: "You are running as a scheduled cron job" on Hermes, `[cron:<id> <name>]` on OpenClaw. On OpenClaw a request over 8 MB also keeps its error.

The runtime then sees a success, so whatever reads a turn's result must recognise the notice:

- The reply names its model `agentbarn-notice`, and its ID starts with `chatcmpl-agentbarn-notice-`.
- The proxy's record in the container (`/tmp/agentbarn-llm-terminal-error.json`, one per model key when the pod has Bots) keeps each notice it gave as a reply, with its code and time, besides the last error. A later error doesn't remove them.
- A turn failed when its final text is a notice given since the turn started, or ends with one as its last paragraph, because OpenClaw puts what the Agent wrote earlier in the turn in front of it. Web Chat, Email and Workflow steps use this rule, also when turns overlap. The Tasks plugins use the model name and the reply ID instead ([Agent Tasks](../features/agent-tasks.md)).

### Progress messages

The `agentbarn-notices` plugin gives every Agent and Bot an `agentbarn_progress` tool that posts a short message in the chat and thread the Agent is answering. The plugin enforces the limits for each turn: the first post is the start message, later posts are refused within 10 minutes of the last one, and a turn has at most 5 of them. A post the chat app rejects doesn't count. On Hermes a send with no answer after 30 seconds does count, because the message may have arrived.

- **Hermes** sends through the platform adapter of the profile the plugin is installed in, so a Bot posts from its own account and never from its Parent Agent's. It records the post in Hermes' delivery ledger, as `post_to_room` does. The turn comes from `pre_llm_call`'s turn ID.
- **OpenClaw** sends with the tool context's `delivery`, which OpenClaw binds to the turn's channel, account and thread. The turn comes from `before_agent_run`'s run ID, so a retry of a run keeps its limits.

The tool refuses, and tells the Agent to carry on, in Web Chat, Email, Workflow steps, the startup run, scheduled runs and subagents. It also refuses where the runtime gives it no way to post, such as an OpenClaw channel that delivers through the gateway, and on Hermes when Verbose mode is on for that chat app. The `agentbarn-listen-in` guards block it on every listening turn.

Where the tool can post, the plugin reminds the Agent to use it, in the tool result the model reads next: when a turn has run for a minute without a start message, and when 10 minutes have passed since the last post and updates are left. On Hermes the reminder is on two results in a row unless the Agent posts in between, because Hermes keeps only the first plugin's change to a result and the Tasks plugin may take one. On OpenClaw it is given once, through the plugin's tool-result middleware (`contracts.agentToolResultMiddleware`): what a plugin adds in `tool_result_persist` is saved but does not reach the model during the turn. A listening turn gets no reminder.

Hermes' own "Working" line is off for every connected chat app (`long_running_notifications: false` in the generated `display.platforms` settings). OpenClaw's temporary "Working" card stays.

### Turns that change no file

OpenClaw ends a turn, with no reply, when `write`, `edit` or `apply_patch` finds nothing to change: it doesn't call the model again. That happens when an Agent saves a file that already has the same content. The OpenClaw `agentbarn-notices` plugin lets the model answer instead, by returning `terminate: false` from its tool-result middleware. It does so for every session, chat apps and scheduled runs included, for at most 3 such results in a turn. After that OpenClaw's own stop applies, because it also breaks a model that repeats the same call. Failed calls and results of other tools are left as they are.

### Option buttons in Telegram

An OpenClaw Agent offers choices with the `message` tool. OpenClaw 2026.8.2 lets only a plugin handle a press on a Telegram button that has an explicit `callback` action, and answers "This action is no longer available." when none does. A button with only an ordinary `value` reaches the Agent as the message `callback_data: <value>`; a value that starts with `/` is sent as it is. The OpenClaw `agentbarn-notices` plugin therefore turns `callback` actions into plain values when the Agent sends buttons or options to Telegram. Link and command buttons, and messages to other chat apps, are left as they are.

It does this in a trusted tool policy (`contracts.trustedToolPolicies`), not a `before_tool_call` hook. OpenClaw gives every such hook the original call and keeps only the last hook's parameters, so on an Agent with Bots `agentbarn-bot-env` would undo the change. OpenClaw 2026.11.35 delivers these presses itself; check whether the policy is still needed when the OpenClaw version changes.

## Connection failure recovery

Communications runs bounded maintenance instead of a provider-session supervisor. Every five seconds it scans up to 100 enabled, non-retired Email Connections by ID, validating stored settings/credentials and the environment's Email configuration. Successful validation records `CONNECTED`; configuration failure records safe `ERROR` diagnostics and is retried on subsequent scans. This status describes configuration readiness, not provider connectivity. Health checks lock the Email row and check its revision/enabled state; unchanged status and safe error fields preserve the row and `last_health_at` without an UPDATE, so concurrent replicas emit one status transition and stale validation cannot overwrite a changed or retired Connection. No ingress tasks or leases are acquired; Web Chat and native Connections are excluded from configuration maintenance. Retention prunes at most 2,500 content-free journal rows older than `COMMUNICATION_JOURNAL_RETENTION_DAYS` (default 31) per cycle across all Platforms, using skip-locked batches between replicas. Full batches continue next cycle; drained sweeps wait five minutes, and failed sweeps retry next cycle without preventing Email checks. Connection and Delivery transitions remain in that journal, with allowlisted/redacted error codes and summaries on write and on legacy reads. Outbound claims preserve per-conversation order, and each gateway retry reuses the durable Delivery's stable provider idempotency key. The Communications metrics endpoint refreshes low-cardinality status, queue, latency, outcome, and policy-disposition metrics from durable rows.

The retired gateway driver event and per-Connection provider webhook routes are absent (`404`). Teams authentication/admission remains at the product API public relay. Email enters through the product API's mailbox-addressed route; the identical authenticated Email route remains in Communications only for Workers whose deployed URLs still point directly there. Remove that compatibility route once deployed Worker destinations are confirmed to use product API ingress. Email address resolution accepts only active, enabled Email Connections. Historical native replies also return `409` after runtime authentication and Agent-scoped source lookup, including idempotent retries. Native completion and lease-renewal callbacks return `404` and do not alter historical Delivery state. Claims and expired-lease recovery cannot revive native work. The outbound processor checks ownership again before provider send, and stale native outbound completions leave Delivery state and Journal history unchanged. Ingest continues to mirror native transcripts and Journal observations independently of gateway Delivery rows.

The native gateway retirement data revision cancels only Slack/Discord/Telegram/Teams Deliveries still `PENDING` or `PROCESSING`, in 1,000-row statement batches. It clears delivery claims, lease expiry and awaiting-input state, stamps cancellation/completion, and records `NATIVE_GATEWAY_RETIRED` with a content-free reason. Each changed Delivery gets one `policy_rejected` journal entry in the same transaction: this represents denial under fixed native ownership, not a provider delivery, model completion, or recovery. Existing stage/status values keep pre-rollout readers compatible. Repeating the cleanup does nothing to already-terminal rows; downgrade never requeues work or erases retirement history. Connection state/credentials, transcript bodies, original journals, terminal outcomes, and Web Chat/Email Deliveries are preserved. Live queue depth/age and Prometheus queue gauges include only gateway Platforms even before cleanup; historical Delivery counts remain readable. Cancellation stays outside handled-rate and response-time coverage under the [business-value contract](../features/business-value.md#metrics).

Connection reads report their effective `transport` (`gateway` or `native`) and supported `recovery_actions`. Native Connections offer neither gateway reconnect nor Delivery retry: both mutations return `409` with Agent restart guidance before changing revision, health, Delivery state, journal, or audit events. The reconnect compatibility endpoint advertises only its terminal conflict response; the UI exposes no reconnect mutation or control. Gateway Connections without supervised provider sessions (Web Chat and Email) also reject reconnect, while gateway-owned outbound dead-lettered Deliveries retain retry. Authorization and scoped Connection lookup precede these conflicts, preserving `403` for a visible Agent without update permission and `404` for missing or concealed resources. Native recovery uses the existing Agent lifecycle controls and their `agent.lifecycle.manage` Permission.

The dashboard combines supported recovery actions with the actor's `agent.update` Permission and shows restart guidance for native transport. When an older API omits recovery metadata, it accepts the response but hides recovery controls. Connection diagnostics, journal history, and per-Delivery timelines remain readable after a Connection moves to native transport.

## Hermes scheduled-run context

Hermes scheduled runs are isolated sessions: they do not inherit Slack thread or interactive-session history unless a job explicitly supplies continuity context. They do load the agent's persistent `MEMORY.md` and `USER.md` stores into the system prompt, using the same enabled memory configuration as interactive runs. This contract requires Hermes `v2026.8.19` or newer and is verified inside the pinned base image because an API-side builder test alone cannot prove runtime behavior.

Each scheduled run therefore adds a session to `state.db`. Hermes' `sessions.auto_prune` keeps 30 days of every session and runs only when the gateway starts, which let one Agent's cron transcripts fill its 1 GiB volume. `start.sh` runs `scripts/hermes/session-prune.py` before the gateway and then daily: it deletes ended, unpinned cron sessions older than 7 days from the Parent Agent's `state.db` and each Bot profile's (`profiles/<bot-id>/state.db`, where Hermes keeps that profile's cron runs). It deletes one day of sessions per transaction, because one transaction over weeks of backlog grows the WAL by about half of what it deletes, enough to fill a nearly full volume. It never runs VACUUM; SQLite reuses the freed pages. Job results in `cron/output` are kept.

Hermes Agents have two intentional writable mounts: `/opt/data` for Hermes-owned
state and `/workspace` for the persistent Agent workspace. The base image sets
`HERMES_WRITE_SAFE_ROOT=/opt/data:/workspace`, so Hermes' file tools may write
only under those roots; the image smoke test pins both the allowed and denied
paths. Agents pick this up when they run a base image at `0.2.4` or newer.
Hermes' curated `USER.md` and `MEMORY.md` live under
`/opt/data/memories/`; daily notes written as `memory/YYYY-MM-DD.md` remain
workspace files under `/workspace`.

OpenClaw has no ambient model-backed heartbeat: Agent Barn writes
`agents.defaults.heartbeat.every: "0m"` and `target: "none"` on every start,
so only explicit Agent cron jobs initiate proactive work. The OpenClaw startup
script replaces this policy rather than inheriting an older PVC-held value. A
pre-2026.8 workspace is detected from its runtime-owned state markers and is
migrated once with non-interactive `openclaw doctor --fix` before the gateway
starts, after the config and plugin directories are prepared so doctor validates
the config Agent Barn just wrote; healthy workspaces never run the broad doctor
repair during startup. A failed migration is logged and does not stop startup.

Official OpenClaw plugins are npm-installed onto the PVC at the core's version
by `openclaw-plugins.sh`, which `start.sh` sources. A plugin whose package is
present but missing any runtime entry file it declares (an install that stopped
partway, or files lost from the volume) is put back with `npm install` in its
existing npm project and re-indexed with `openclaw plugins registry --refresh`.
OpenClaw's own repair commands cannot do this: they abort on the install record
the damaged plugin still holds, and the gateway refuses to start until the files
are back, so without the repair the Agent crash-loops.

Cron delivery is automatic. When a scheduled run has nothing actionable to deliver, its final response must be exactly `NO_REPLY`, the only marker both runtimes suppress: OpenClaw delivers `[SILENT]` verbatim and Hermes delivers `HEARTBEAT_OK` verbatim, so the policy overrides any marker a template names for scheduled runs. Ordinary prose such as `Nothing to flag today.` is a deliverable message, not a private acknowledgement. The appended Scheduled runs policy carries this silence rule and native origin/home-target guidance, including the startup HTTP-session boundary and repair of old jobs. The prompt no longer routes sends through `agentbarn-message`; native scheduler delivery belongs to the runtime. Hermes gives Agents no send tool and disables its `messaging` toolset in cron runs, so the policy also says that when a scheduled run has no tool for sending a message, the message a template asks for is written as the final response, without looking for another command or mentioning the missing tool. A Hermes cron run whose job has no `workdir` loads SOUL.md but not `/workspace/AGENTS.md`, so the Hermes SOUL.md carries the platform-rules block and the Scheduled runs policy as well. Native message-tool access and context restrictions are separate from this scheduled-run prompt.

## Telemetry and costs

Agent runtimes report messages and tool-call state to the separate Ingest API using the per-start ingest key. Ingest authentication currently remains valid after stop because status is not checked and the stored key is not cleared. Costs follow a separate path: a CronJob syncs LiteLLM's spend log into the `cost_record` table every 15 minutes, attributes each row through each agent's LiteLLM key identity, and recovers costs LiteLLM failed to record by asking OpenRouter what it charged. The API reads that table, not the proxy.

## Service deployment

`../../helmfile.yaml.gotmpl` orders PostgreSQL releases, the application database's PgBouncer, LiteLLM, API, UI, and the monitoring stack. Every API-image workload reaches the application database through that pooler in transaction mode, and only the migration hook connects to PostgreSQL directly; see [connection pooling](connection-pooling.md). The API chart deploys separate product, Ingest, Communications, credential gateway, and optional Memory processes; the Communications Service is reachable internally by runtimes and exposes only the provider-webhook prefix through ingress. The UI ingress sends `/api` and the two OAuth discovery prefixes under `/.well-known` on the UI host straight to the API Service and everything else to the UI pod's nginx, which serves the built files and forwards only `/llms.txt` and the Share Link page (`/s/{token}`) to the API, so browser API calls stay same-origin without a hop through the UI pod. The UI chart therefore requires `apiBackend.serviceName` (chart 0.8.0). In local development the Vite dev server proxies `/api` and the same paths to the API. API deployment mounts Kubernetes access so the product service can manage Agent resources. An API Helm hook runs Alembic before installation or upgrade, on a direct connection. Helmfile always enables the Memory gateway, which runs on port 8003 with its own Hindsight auth-key reference; Hindsight and its pgvector database have separate releases. CI supplies Hindsight's database, backend-authentication, and internal-settings credentials from environment-specific GitHub Secrets. Hindsight's pre-install/pre-upgrade Job generates its platform LiteLLM key without a key-level budget cap using the same delete/generate/Secret-update pattern as the API key hook; the backend loads the key from its own Secret. Deployment syncs Hindsight first and passes only the generated key hashes to the API release for cost attribution. Hindsight resolves its model and Organization team credential through the API workload's internal port-8004 listener with its separate settings credential; ingress routes no traffic to that listener; the gateway holds neither LiteLLM master access nor key-encryption credentials. Agent pods disable automatic ServiceAccount token mounting. See [Agent Memory](../features/agent-memory.md) for gateway contracts and [operations](../guidelines/operations.md#agent-memory-deployment) for configuration.

The API image also runs Domain Event delivery workloads with different commands: a Dramatiq worker deployment processes committed Event Delivery IDs from Redis, and a periodic job runs the one-shot Event Delivery reconciler. The same worker consumes the `playbook_extraction` queue, running each [Playbook Extraction](../features/playbooks.md) once with no automatic retry; it receives `LITELLM_BASE_URL` to call models with the source Agent's key. It consumes the `template_check` queue in the same way for [Template Checks](../features/templates-and-skills.md#template-checks), whose LiteLLM key the worker creates on the first check. It also consumes the `web_chat_titles` queue, naming a new [Web Chat](../features/web-chat.md) chat on the Agent's model and key; a job queues itself again, with Dramatiq's delay, while it waits for the Agent's first reply, and a failed model call is not retried. Communications uses PostgreSQL-backed leases and durable Communication Deliveries, distinct from Domain Event delivery.

The Sync Engine is a separate Deployment of the API image (`api/sync_engine_main.py`, chart value `syncEngine`). Every 30 s it runs [Agent file sync](../features/sync-provider/README.md#agent-file-sync) for each active Sync Provider Connection whose provider supports it.
- **Pod lifecycle:** it uses a non-overlapping rolling update like the worker, and has one replica. A per-connection PostgreSQL advisory lock still keeps two copies off the same connection during a rollout.
- **Liveness:** the probe fails when the heartbeat file is older than `syncEngine.heartbeatMaxAgeSeconds` (600 s). The engine writes it after each page of changes, each connection and each completed pass, so a long pass stays alive.
- **No Kubernetes access:** the engine never calls the Kubernetes API, so its pod sets `automountServiceAccountToken: false` and mounts no kubeconfig. It keeps the release's service account name, like every other Deployment in the chart, but receives no credential for it.
- **What it needs:** the API Secret. It needs no Redis, no LiteLLM and no Kubernetes access.
- **Local runs:** `make dev-sync-engine`, or the `sync-engine` Compose service.

Periodic jobs run on a job engine, not as CronJobs ([ADR](../adr/2026-12-15-hatchet-runs-platform-jobs.md); delivery state in the [epic log](../features/platform-jobs/CHANGELOG.md)). `api/jobs_app.py` holds one registry of the jobs (name, UTC cron, time limit, entry point, retries) and is the worker that runs them.
- **The engine is behind a seam:** `api/core/jobs.py`, `api/jobs_app.py` and the job modules must not import the engine's SDK. The worker asks a `JobEngine` to serve the jobs, and the engine calls `run_job` for each run. `api/infrastructure/hatchet.py` is the one Hatchet implementation.
- **Where it runs today:** locally, `./run.sh` starts the engine and the jobs worker (`make jobs-up` alone), and nothing else runs the jobs. In clusters every deploy installs the `hatchet` release (the engine) and the jobs worker: every job runs on the engine, and the chart has no CronJobs.
- **The engine's database:** a `hatchet` database on `postgres-app`, owned by a `hatchet` role capped at 30 connections; a pre-install and pre-upgrade hook in the chart creates both with the server's administrator account and resets the role's password and limit on every deploy. The chart makes that password, and the dashboard administrator's, on the first install and keeps them in the `hatchet` Secret. The engine's queries go through `pgbouncer-app`, which checks the `hatchet` role against PostgreSQL's own password for it and gives its database 15 server connections; its schema changes and `LISTEN` sessions connect to the server directly ([connection pooling](connection-pooling.md)).
- **One place per job:** `JOBS_ENABLED` names the jobs the worker runs (empty means all). In clusters the API chart renders it through the helper `agentbarn-api.jobSwitches`: every job whose chart switch is on runs on the `<release>-jobs` worker Deployment, and a job whose switch is off runs nowhere. Locally `JOBS_ENABLED` in `.env` narrows the worker's jobs the same way.
- **The dashboard:** reached with `kubectl port-forward` by default. An environment that sets `HATCHET_HOST` (staging and production from `deploy.yml`, the public instance from the `PUBLIC_HATCHET_HOST` variable) gets an Ingress for the whole host and the engine's URL and session cookie on it; the engine refuses tokens minted under another URL, so the hook below mints a new one when the host changes ([operations](../guidelines/operations.md#in-a-cluster)).
- **Worker token:** a hook in the `hatchet` chart runs after each install and upgrade and keeps a token in the `hatchet-jobs-token` Secret, minting one only when the Secret has none the engine accepts or it expires within 60 days. The engine's signing keys are on the `hatchet-config` volume, which Helm keeps when the release is removed.
- **One process per pass:** `run_job` starts each pass as a child process (`python -c "from <module> import main; main()"`), so a pass has fresh module state and its own database connections, and the worker holds none between runs. The one worker still holds the credentials of its most privileged job (cluster kubeconfig and Garage management), and every pass inherits them.
- **Overlap, limits and retries:** a tick that finds the job still running is dropped. The worker kills a pass at the job's time limit; the engine's own timeout is longer, so it never frees a job's place while the process is alive. A failed pass is retried as often as the job's registry line says, each attempt with the whole time limit; a pass that was stopped is not retried. The registry in `api/jobs_app.py` is the only place a schedule, time limit or retry count is set; `api/tests/unit/test_jobs_app.py` fails when it and the chart's switches name different jobs.
- **Cancel kills the pass:** when the engine reports a cancel the worker sends the process SIGTERM, then SIGKILL after ten seconds. The engine frees the job's place at once, so a tick that lands within those ten seconds can start beside a pass that is still shutting down.

The k3s deploy workflow builds API and UI images under moving environment tags, passes those tags into Helmfile as `API_IMAGE_TAG` and `UI_IMAGE_TAG`, and applies Helmfile. The current convention is `latest` on `main` and `latest-staging` on the `staging` branch. The API image is the exception to "deploys the tag": it is pushed without a tag, deployed as `<tag>@sha256:<digest>` so the migration hook and rollout use exactly that image, and re-tagged only after the sync succeeds, so a failed migration cannot move the tag under running pods ([`../guidelines/operations.md`](../guidelines/operations.md#versioning-and-releases)). Component change detection compares the current commit with the latest successful deploy run for that branch; failed runs therefore leave their entire source range pending for the next attempt. Manual dispatches and missing or non-ancestor baselines rebuild all components. Manual and bundled release flows also pass explicit API/UI tags; chart metadata is not used as the source of truth for API/UI images.

Hosted public production is a separate workflow (`.github/workflows/deploy-public.yml`) that runs only on `vX.Y.Z` tags, pushes those tags to `registry.agentbarn.dev`, and helmfile-syncs the Talos cluster. k3s remains the AAI Labs testing ground. See [`../guidelines/operations.md`](../guidelines/operations.md#public-cluster-talos) and [`../adr/2026-08-27-public-cluster-release-tags.md`](../adr/2026-08-27-public-cluster-release-tags.md).

Every release's namespace and `needs:` entries are templated on a `NAMESPACE` env var (default `agent-farm`), which is how the `staging` branch deploys a fully separate stack into `agent-farm-staging` instead of prod's `agent-farm`. See [`../guidelines/operations.md`](../guidelines/operations.md#staging-environment) for the operator runbook and [`../adr/2026-07-13-staging-environment-namespace-isolation.md`](../adr/2026-07-13-staging-environment-namespace-isolation.md) for why namespace isolation was chosen over GitHub Environments or a second cluster. The public cluster also uses `NAMESPACE=agent-farm`; isolation from k3s is the cluster boundary, not a third namespace name.

## Observability

`../../helm/monitoring/` deploys namespace-scoped Prometheus, Grafana, and Alertmanager charts. The product API exposes platform probes on `:8000`, Ingest exposes telemetry metrics on `:8001`, Communications exposes HTTP metrics on `:8002`, and the credential gateway exposes HTTP and token metrics on `:8003`; the egress proxy exposes its own on its pod's `:8003`, and the `EgressProxyDown` alert is critical once no proxy pod has answered for three minutes; LiteLLM and Agent health services retain their existing scrape targets. The job engine exposes its own run and worker metrics on its pod's `:9090`, which the alerts for stopped jobs read ([operations](../guidelines/operations.md#in-a-cluster)). Alert rules route through Alertmanager, and Grafana dashboards are provisioned from chart ConfigMaps.

Each Agent's healthz server also reports its own container's CPU and memory, read from the cgroup v2 files, on the same `/metrics` page the `agent` scrape job already reads. The product API queries that Prometheus over HTTP with the monitoring basic-auth password to show Agent Resource Usage; helmfile passes `MONITORING_WEB_PASSWORD` to the `agentbarn-api` release directly, since the monitoring release deploys after it. The chart's cAdvisor and kubelet jobs stay disabled, so the figures come only from the Agents themselves. See [`../features/resource-usage.md`](../features/resource-usage.md).

## Restore point Jobs

Capture and restore run as `batch/v1` Jobs rather than pods managed by the API, and reuse the
API's own image so the archive logic and its exclusion sets are always the same build as the
API that scheduled them — `API_IMAGE` is rendered from the same chart expression as the API
container's `image`. Nothing new is built or published.

Both mount the Agent's `agent-<uuid>` PVC, which is why they require a stopped Agent. ReadWriteOnce is not the guarantee it looks like here: it is enforced per node for attachable volumes, and the default `local-path` provisioner is a bind mount with nothing to attach, so two pods on one node can hold the same directory. The API therefore waits for the Agent's pod to disappear before creating either Job, rather than trusting the Agent's stored status — stopping deletes the Deployment and returns immediately while the pod lives out its termination grace period. Capture
mounts the Agent volume read-only alongside a fresh per-restore-point PVC. Restore mounts
three — the Agent volume writable, the new Pre-Restore destination, and the chosen archive
read-only — and performs the safety-net capture and the extraction in one process, so the
backup is on disk before anything is wiped.

The wipe is not total. A short per-runtime list of paths survives it — Hermes' `config.yaml`,
OpenClaw's `openclaw.json` and `npm/` — because each runtime *merges into* its configuration
rather than rewriting it, and OpenClaw's plugin store holds install records and a host link into
the runtime image that only a network install recreates. Destroying them leaves the runtime
unable to boot with no way back: `gateway.mode` disappears from a regenerated `openclaw.json`,
and the plugin reinstall fails on the missing host peer link. That list is a strict subset of the
archive exclusions and is deliberately much smaller than it, because for the remaining excluded
paths the wipe is the only thing that prunes them — the aai-cli store and the skills directory
are both written additively at boot, so sparing them would leave a revoked credential or a
removed skill in place.

Capture and restore share one rule about what an archive may hold: every member is offered to the
same `tarfile.data_filter` the extraction applies, against a neutral destination, and anything it
refuses is dropped at capture with a count reported alongside the archive size. The neutral
destination matters — the filter is destination-sensitive, so a link resolving inside the volume's
live mount point still escapes the restore target, and filtering against the live path would let it
through. Hand-written rules about which links to keep drifted from what extraction actually
accepts, and each divergence failed a whole restore; deferring to the filter removes the class
rather than the case.

The wipe is total, and the archive is what puts state back. OpenClaw's npm plugin store is
captured rather than excluded, so the packages and the records of them in `state/openclaw.sqlite`
roll back together instead of disagreeing; the one thing an archive cannot carry is the store's
link into the runtime image, which the capture filter removes and `start.sh` recreates on the next
boot. Hermes' `.cache` is excluded as regenerable bulk. Sparing paths from the wipe was tried and
reverted: it left current packages beside capture-time records, and the wipe is the only thing
that prunes a revoked credential from the aai-cli store or a skill the Agent no longer has.

The Job runs as root. Extraction then applies the ownership the target volume already had,
read before the wipe, because the two runtimes differ: Hermes' init container chowns `/opt/data`
recursively, while OpenClaw's chowns only the mount point, so a restore cannot rely on the next
start to repair ownership. Ownership is re-applied with `lchown` and skips the preserved paths:
the preserved npm store links to a path inside the *agent* image, which the Job's own image does
not have, so following it would abort a restore whose target is already wiped.

The API learns each Job's outcome by reading its status, and its archive manifest by reading
the Job pod's logs — the manifest is written onto the restore point's PVC, which the API cannot
mount. Distinct exit codes separate a failed safety-net capture, where the Agent volume was
never touched, from a failed extraction, where it was.

A row's status is otherwise only resolved when someone reads it, so a periodic job runs the same
resolution on a schedule and reclaims what no row owns. It matches a Job or PVC back to its row
through the `agentbarn.io/restore-point-id` label, falling back to the resource's own generated
name — never through `job_name`, which is cleared when a row goes terminal. The name fallback is
what reaches resources created before that label existed; both routes are exact, because the
builders generate the names. Because that pass deletes storage from a list-and-compare, it skips
resources younger than a minimum age, caps deletions per run, refuses to delete a resource
identifiable by neither route, and fails no rows at all when the volume listing is empty or
failed.

### Archives in Garage

With `RESTORE_POINT_STORAGE=garage` no restore point volume is made. Capture streams a
zstd tar of the Agent volume as a multipart upload to `<restore-point-id>/archive.tar.zst`
in the Agent's restore-point bucket, stopping at what it was granted: the rest of the Agent's
`RESTORE_POINT_MAX_BYTES_PER_AGENT`, or at most half of Garage's spare space unless the Agent's
last archive or its volume's size asks for more. The grant is recorded
(`archive_reserved_bytes`) and set aside from the free space while the capture runs, so captures
running together can't fill Garage. Garage's bucket quota refuses the upload as a second bound. The manifest in the Job's log
adds the object key and the archive's SHA-256. Restore reads the archive twice: a
validation pass that applies the same member checks and compares the checksum, then,
after the wipe, an extraction pass over the same object version (`If-Match`). That second read
is opened before the wipe, so an archive replaced in between, or a Garage that stopped
answering, is refused with the volume untouched. Before either pass,
and before any safety copy, the restore judges whether the files fit the volume from the
`content_bytes` the capture recorded; only an archive without it, such as one copied over
from a volume, is read once more to measure them. The owner and permissions of the
captured volume, which a restore onto a new volume gives back, travel in the object's
metadata instead of a manifest file. A restore's safety copy goes to the same bucket. Archives stored on volumes before a switch are still read
from their volumes.

Each Job reaches Garage with a key of its own, valid for that one bucket and expiring a
little after the Job's own time limit. The key is in a Secret the Job owns, created just
after the Job (its pod waits for it), so the Secret goes when the Job does. The API
revokes the key as soon as it sees the Job finish. A capture Job gets a second try, so one
failed pod does not finish it: the API waits for the Job's `Failed` condition before it fails
the restore point, revokes the key or lets the Agent start again. A Job first waits up to a
minute for Garage to accept a connection, since a pod can start before the cluster's network
lets it reach Garage and a restore gets no second try. The API and reconciliation reach
Garage's admin port; Job pods reach only its S3 port, through
`RESTORE_POINT_S3_JOB_ENDPOINT_URL` when that differs from the API's endpoint.

Reconciliation adds a Garage pass. It checks that the archives of ready restore points
still exist, oldest-checked first and a bounded number per run, and fails the ones that
are gone, except a moved one that still holds its old volume: that goes back to the volume. It deletes objects in a sample of buckets that no restore point owns, once they
are older than the same minimum age, and aborts unfinished uploads older than a day. It
revokes Job keys that have expired or whose Job is no longer running, and skips that step
when the Job listing failed.

With `RESTORE_POINT_TRANSFER_ENABLED`, reconciliation then moves restore points still on
volumes into Garage. A transfer Job (mode `transfer`) mounts the old volume read-only,
uploads its `archive.tar.gz` unchanged to `<restore-point-id>/archive.tar.gz` and reads it
back to compare the SHA-256 before printing the manifest. One conditional update then
switches the row to Garage, once the API has seen the object there at the size the capture
recorded. Passes can overlap (the job and a run by hand), so only the pass whose update
settles a transfer cleans up after it: to a pass holding a stale row, the object may already
be the only archive. The row keeps naming the old volume, which reconciliation deletes after
`RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS`. It first checks that Garage still holds the whole
archive, and points the row back at its volume when it does not. It then records
`pvc_released_at` before it deletes the volume, and from that moment the rollback leaves the
row in Garage; a release cut short is finished by the next run. A row with a transfer Job is neither
restored, deleted nor trimmed by retention, because two Jobs cannot share its
ReadWriteOnce volume across nodes. The operations guide has the settings, the cutover and
the rollback. Why the archives moved is recorded in
[`../adr/2026-12-02-restore-points-stored-in-garage.md`](../adr/2026-12-02-restore-points-stored-in-garage.md).

CSI `VolumeSnapshot` is deliberately unused; see
[`../adr/2026-09-10-restore-points-use-tar-jobs-not-csi-snapshots.md`](../adr/2026-09-10-restore-points-use-tar-jobs-not-csi-snapshots.md).

## Kubernetes client constraint

Kubernetes `stream()` and `portforward()` temporarily monkey-patch `ApiClient.request` while establishing WebSocket connections. They use a dedicated `CoreV1Api` and `ApiClient` so concurrent REST operations cannot hit the patched handler; keep streaming and ordinary CRUD clients isolated.

## Source map

| Concern                         | Source                                                                          |
| ------------------------------- | ------------------------------------------------------------------------------- |
| Runtime orchestration           | `../../api/domains/agents/service.py`                                                 |
| Credential gateway process      | `../../api/gateway_app.py`, `../../api/gateway_main.py`, `../../api/domains/credential_gateway/`, `../../helm/agentbarn-api/templates/gateway-deployment.yaml` |
| Egress proxy process            | `../../api/egress_main.py`, `../../api/domains/egress/`, `../../helm/agentbarn-api/templates/egress-deployment.yaml` |
| Runtime versions                | `../../api/domains/agents/runtime_versions.py`                                          |
| Ingest process and routing      | `../../api/ingest_app.py`, `../../api/ingest_main.py`, `../../api/start.sh`                       |
| Communications process and routing | `../../api/communications_app.py`, `../../api/communications_main.py`, `../../api/domains/communications/` |
| Domain Event delivery, Playbook Extraction and Template Check workers | `../../api/worker_app.py`, `../../api/domains/events/worker.py`, `../../api/domains/playbooks/worker.py`, `../../api/domains/template_checks/worker.py`, `../../api/domains/events/reconciliation.py`, `../../helm/agentbarn-api/templates/worker-deployment.yaml`, `../../api/jobs_app.py` (schedule and time limit) |
| Periodic job registry, worker and engine adapter | `../../api/jobs_app.py`, `../../api/core/jobs.py`, `../../api/infrastructure/hatchet.py`, `../../api/tests/unit/test_jobs_app.py`, `../../api/tests/unit/test_core_jobs.py`, `../../api/tests/unit/test_hatchet_job_engine.py`, `../../compose.yml` (`hatchet-lite`, `jobs`), `../../docker/hatchet/jobs-up.sh`, `../../helm/hatchet/`, `../../helm/agentbarn-api/templates/jobs-worker-deployment.yaml`, `../../helm/agentbarn-api/templates/_helpers.tpl` (`jobSwitches`), `../../helmfile.yaml.gotmpl` (`hatchet`) |
| Agent Restore Point reconciliation | `../../api/domains/restore_points/reconciliation.py`, `../../api/domains/restore_points/constants.py`, `../../api/jobs_app.py` (its schedule) |
| Shared Kubernetes builders      | `../../api/domains/agents/builders/common.py`                                         |
| Hermes builders                 | `../../api/domains/agents/builders/hermes.py`, `../../hermes-base/`                         |
| OpenClaw builders               | `../../api/domains/agents/builders/openclaw.py`, `../../openclaw-base/`                     |
| Private Agent trigger admission | `../../api/domains/agents/scripts/agent-trigger-server.py`, `../../api/domains/agent_webhooks/dispatch.py` |
| Skill and integration artifacts | `../../api/domains/agents/aai_cli_artifacts.py`, `../../api/domains/agents/aai_cli_skills/bundled/skills/`, `../../api/domains/agents/gog_artifacts.py` |
| Provider clients                | `../../api/infrastructure/slack/`, `../../api/infrastructure/telegram/`, `../../api/infrastructure/discord/` |
| Kubernetes client               | `../../api/infrastructure/kubernetes/`                                                |
| Connection pooling              | [`connection-pooling.md`](connection-pooling.md), `../../helm/pgbouncer/`                 |
| Charts and release ordering     | `../../helm/`, `../../helmfile.yaml.gotmpl`                                                 |
| Deployment workflow             | `../../.github/workflows/deploy.yml` (k3s), `../../.github/workflows/deploy-public.yml` (Talos public) |
| Monitoring stack                | `../../helm/monitoring/`                                                               |
| API metrics                     | `../../api/core/metrics.py`, `../../api/domains/communications/metrics.py`             |
| Agent CPU and memory series     | `../../api/domains/agents/scripts/hermes/healthz-server.py`, `../../api/domains/agents/scripts/openclaw/healthz-server.js`, [`../features/resource-usage.md`](../features/resource-usage.md) |
| Local Prometheus (k3d)          | `../../docker/k3d/k3d-monitoring.sh`, `../../docker/k3d/monitoring-values.yaml`         |

## Change impact

A change to Gateway Token issuance, revocation, or resolution affects agent start and stop, the gateway process, and the Helm gateway Deployment. Runtime changes must be checked against both runtime builders, images/base configuration, Agent lifecycle tests, telemetry, and the versioned Communications protocol. Platform changes belong at the Platform Plugin seam and require plugin, gateway, Connection CRUD/schema, and delivery tests rather than runtime branches. Chart template/value changes require the chart `version` bump according to `../../AGENTS.md`.
