# Agent Bots

Not yet available. This is the contract the AF-425 (Hermes) and AF-445 (OpenClaw) slices implement; delivery state is in the [epic log](agent-bots/CHANGELOG.md). The decisions are in [Bots share their Parent Agent's gateway](../adr/2026-11-05-bots-share-their-parent-agents-gateway.md) and [OpenClaw Bots are agents in their Parent Agent's gateway](../adr/2026-11-11-openclaw-bots-are-agents-in-the-parent-gateway.md).

A **Bot** is a full Agent created from its **Parent Agent**'s page. It has its own Template, Skills, Agent Secrets, Communication Connections, Configured Model, LiteLLM key and spend limit, Agent Memory, sessions and Agent Access. It runs in its Parent Agent's pod, as a Hermes profile or an OpenClaw agent, so creating a Bot never adds a pod.

## Rules

- Same runtime. A Bot takes its Parent Agent's runtime, Hermes or OpenClaw, and a Parent Agent and its Bots never mix runtimes.
- One level. A Bot cannot have Bots, and a Parent Agent is never itself a Bot.
- A Bot belongs to its Parent Agent's Organization, and its parent link never changes.
- At most the Organization's [Bot Limit](identity-and-organizations.md#bot-limit) of Bots per Parent Agent (5 unless a Platform Administrator sets another, 10 at most). Bots take no place in the Organization's Agent Limit: they run in their Parent Agent's pod, so an Organization limited to one Agent can still give it Bots. Tier Holds hold Parent Agents only; a held Parent Agent's Bots stop with it.
- The Parent Agent is the first bot: it keeps its own profile or agent, Template and Connections.
- Bots appear only inside their Parent Agent. Home and Agent lists show Parent Agents; a Bot keeps its own Agent id and URL. `GET /organizations/{organization_id}/agents?include_bots=true` also returns the Bots the caller can read, each with its `parent_agent_id`. Home (the Team page) uses it once to show each card's Bots and each list row's Bot rows ([Agents](agents.md)), the Organization Tasks page to name and filter by Bots, and the workflow Run dialog and editor to offer a Bot to run as or as the default Agent.

## Lifecycle

The pod belongs to the Parent Agent.

- Start, stop, restart, Agent Size, image updates and Restore Points act on the Parent Agent and are refused on a Bot. There is no way to stop one Bot.
- A Bot's status mirrors its Parent Agent's, except that a Bot whose own setup fails is in error while the others run; a Bot whose model its Organization can no longer use fails this way, recorded as `MODEL_UNAVAILABLE` ([Agents](agents.md#state-model)). When the Parent Agent fails to start or its runtime exits, its Bots go into error with it and their runtime keys are revoked.
- Changing a Bot restarts the Parent Agent and all its Bots (Apply & Restart), also when the Bot is in error while its Parent Agent runs.
- Deleting a Bot takes effect at the Parent Agent's next restart; its ConfigMap and Secret stay until the Parent Agent stops. Deleting the Parent Agent deletes its Bots and removes the ConfigMap and Secret of every Bot, live or deleted.
- A Bot on a tier hold is not served. Holding a running Bot, or switching off one of its Slack, Telegram or Discord Connections, restarts its Parent Agent without it. A held Bot keeps its data and is served again once released and the Parent Agent restarts.
- Every start issues each Bot fresh runtime keys. The LiteLLM key is created once per Agent and kept across starts.
- On Hermes, every start prunes each served Bot's ended sessions as Hermes's gateway prunes the Parent Agent's: those inactive for 30 days, at most once a day, under the Bot's own `sessions` settings. The gateway prunes only the Parent Agent's `state.db`, so `bot-setup.py` runs the same Hermes call in each Bot profile. A prune that fails is logged and the Bot is still served. Ended cron sessions are kept for 7 days only, in the Parent Agent's and every Bot's `state.db`: `session-prune.py` prunes them at every start and then daily (see [runtime and deployment](../architecture/runtime-and-deployment.md)).
- A Bot whose runtime material is missing at start is not served, and none of its helpers run. Nothing falls back to the Parent Agent's identity or keys.
- On OpenClaw, a Parent Agent's sessions, scheduled jobs and memory carry over when its first Bot is added and when its last Bot is removed.
- On Hermes, each profile's values are written to an environment file that Hermes expands `${…}` in, so a value with a line break or `${` can't be held. On the Parent Agent it refuses the start, naming only the key; on a Bot it puts that Bot in error.

## What Bots share

Bots have separate configuration and state, not enforced isolation. Everything below is shared by the Parent Agent and all its Bots:

- **Trust boundary.** Every Bot runs as the same user in the same process. A Bot's terminal can read its siblings' credentials (their `.env` files on Hermes, their mounted Bot Secrets on OpenClaw) and the pod's environment, and a prompt injection reaching one Bot can reach every Bot's credentials. Per-Bot Agent Access controls what people see in Agent Barn, not what a Bot can reach. Bots that must keep secrets from each other's users must be separate Agents.
- Volume, CPU, memory, image, logs, and crashes.

On Hermes, Bots also share:

- The working directory `/workspace`, the terminal shell environment, and "always" command approvals.
- The turn limit, set on the Parent Agent and shown read-only on Bots.
- Command approval: either every Bot uses Manual, or none does.
- The run cap of 10 concurrent runs; beyond it a delivery fails.

On OpenClaw, Bots also share:

- Firecrawl and web tool settings. Bots use the Parent Agent's Firecrawl setup and key; a Bot's own Firecrawl credential is refused.
- Automatic memory. Hindsight recall and retain run for the Parent Agent only, and Bot conversations are kept out of the Parent Agent's memory bank.
- The pod's memory limit, which is the Parent Agent's Agent Size and does not grow with Bots. A Parent Agent with two Bots used 890 MiB idle in local testing against the default 1 GiB limit, so a Parent Agent with several Bots may need a larger Agent Size.

Each Bot keeps its own SOUL and instructions, sessions, model and LiteLLM key, scheduled jobs, Tasks, plugin identity, and Agent Barn keys, and its terminal sees its own integration credentials and Agent Barn identity. On Hermes it keeps its own built-in memory. On OpenClaw it keeps its own workspace, and it saves and recalls Agent Memory through the memory tool under its own key.

## Messaging

- Each Bot has its own bot installs: its own Slack app, Telegram bot and Discord bot.
- A Parent Agent and its Bots can connect the same platform, each with its own app or bot. The one refused pair is Agent Barn Telegram on the Parent Agent with a Bot's own Telegram. On Hermes, Agent Barn Telegram sets `TELEGRAM_WEBHOOK_URL` for the whole process; on OpenClaw the pair has not been verified.
- Bots support Slack, Telegram, Discord and Web Chat. Microsoft Teams and Agent Barn Telegram are refused on Bots.
- A Bot's scheduled jobs and webhook results are delivered from the Bot's own account on its own platform. On OpenClaw, the trigger server creates each job owned by its agent and pinned to that agent's account, `default` for the Parent Agent. OpenClaw runs a job an agent schedules as that agent and refuses another agent's job to it.
- On OpenClaw, when an agent's message or scheduled job names a platform, it is sent from that agent's own account there. It is refused when the agent has no account of its own on that platform or names another agent's account, so no agent posts through another's app or bot. A Bot's message that names no platform is also sent from its own account, and is refused where the Bot has none rather than sent from the Parent Agent's. A Bot's job that names no platform is pinned to its own account only when the Bot was asked for it on that account. OpenClaw runs a job under its delivery account and lets a run list or remove its own job only when that is the account the job was asked for on, which is `default` in Web Chat, so a job pinned there could never end its own schedule. Any post from a Bot's session on a platform from an account other than its own is cancelled when it is sent (`message_sending`), so an unpinned job still never posts from the Parent Agent's account. A job a Bot is asked for in Web Chat that names a platform is still pinned, so its runs can't remove it themselves; it can be removed in a conversation. The Parent Agent's is left as it is.
- A Bot's Slack Connection has its own Bot access and Allowed bots, on both runtimes, and the Bot runs its own conversation check and pauses with its own keys; see [Mention gating](../architecture/runtime-and-deployment.md#mention-gating).
- On OpenClaw, a Bot can listen in its own rooms. Room events are set per agent, so only the Bot's own unmentioned messages in its rooms become room events, and the gateway's one listen-in guard reads the Bot's own rooms and its Slack history with the Bot's own app; see [runtime and deployment](../architecture/runtime-and-deployment.md).
- On Hermes, a Bot can listen in its own rooms. Its profile gets its own copy of the listen-in guard and its own startup check, the guard reads only the Bot's rooms, classifies only messages on the Bot's own apps and posts through them, and each Bot always carries its own room list in its platform settings, empty when it has none, so it never falls back to the Parent Agent's process-wide rooms.

## How a pod serves Bots

**Hermes** (`v2026.8.19`): each Bot is a profile served by the one `hermes gateway run` process, with its own `.env` and secret scope. Web Chat reaches a Bot through `/p/<bot-id>`, the terminal passes only the profile's own values through, and scheduled jobs deliver through the job profile's own connections (`hermes-base/patch-bot-cron-delivery.py`).

**OpenClaw** (`2026.8.2`): each Bot is an entry in `agents.entries`, keyed by its Agent id, in the one gateway's `openclaw.json`, and the Parent Agent is `main`. A Parent Agent without Bots keeps today's single-agent configuration.

- `agents.ownership` is `explicit` and `main` owns ambient work. Each Bot has its own workspace and agent directory, which hold its sessions and auth store.
- The Parent Agent is reached as `openclaw/main` and a Bot as `openclaw/<bot-id>`; `openclaw/default` stops working once there is a second agent. Session keys name their agent (`agent:<id>:…`), and the Parent Agent's existing sessions continue as `agent:main:…`.
- Each platform holds one account per agent: the Parent Agent's is `default`, and each Bot's is its Agent id. Every account writes all its own policy keys, and every account has a binding to its agent.
- Each Bot has its own model provider, `litellm-bot-<slot>`, whose key comes from a private copy of the Bot's Secret made at boot. Bot keys never enter the gateway environment.
- The `agentbarn-bot-env` plugin sets each command's environment, after every other plugin. A Bot's commands get the values from its own Secret, its own aai-cli config and its own workspace as the artifact upload root, and every other value from the Parent Agent's Secret is blanked. The exceptions are Firecrawl and the in-pod LLM proxy, which are shared, and the egress proxy's settings, which every command inherits from the pod because OpenClaw refuses a command that sets them itself. On Hermes, `bot-setup.py` writes those settings from the pod into every profile, because Hermes gives a Bot's commands and code runs only values its own profile holds. The Parent Agent's commands keep its own values, and neither can be overridden by the model. The agent comes from the hook, or else from the `agent:<id>:` session key. A command or message from no known agent, or a command from one without a matching Secret, is refused, and so is a code-mode command from a Bot.
- Telemetry, the native-channel observer and the health server file each event under the agent it belongs to: the agent id the gateway gives, else the agent named in the session key, else the channel account. A Bot's events are sent with its own ingest key from its Secret; an event whose agent has no Secret is dropped, never filed under the Parent Agent. The health server reports each channel account's connection under its own agent, lists the Bots the pod serves, and records a spent LLM limit for the key that hit it.
- The `agentbarn-tasks` plugin runs the Task command for each agent with that agent's identity and workspace, a Bot's from its own Secret, so each agent records and is shown its own Tasks; see [Agent Tasks](agent-tasks.md).
- The `agentbarn-workflows` plugin runs the workflow command the same way, with that agent's identity and the conversation's session key, so a Bot acts as itself for the Member it is chatting with; see [Agent workflows](agent-workflows.md).
- Each Bot runs its own communications adapter and trigger server, the trigger server on port `8100 + slot`, through the one gateway as `openclaw/<bot-id>` with the gateway's token. The Bot's adapter takes Web Chat tool status from the `agentbarn-live` plugin on port `8110 + slot`, so each agent's working line shows only its own tools. The Bot's trigger server takes the Bot's own workspace as the artifact upload root, so it puts a workflow step's input files there and clears that folder's leftover ones at start.
- At every start, `init-openclaw.js` replaces the agent entries in the saved `openclaw.json` and removes the multi-agent settings, Bot providers and Bot key references the new config no longer names, so removing the last Bot returns the Parent Agent to one agent. `bot-setup.py` then writes each Bot's workspace and private key file, and removes a Bot it cannot set up from `openclaw.json`. A deleted Bot's files are removed at start and its scheduled jobs once the gateway answers. A scheduled job whose agent no longer exists fails rather than running as another agent.

## Operations

- Logs, diagnostics, resource usage, Restore Points and File Sync belong to the Parent Agent and cover every Bot. Logs cannot be split per Bot.
- A Parent Agent's Restore Point captures every Bot's sessions, memory and scheduled jobs, but not its secrets or generated files. On OpenClaw that keeps each Bot's `agents/<id>` sessions, its own `USER.md` and work in `workspace-<id>`, and its trigger receipts, and leaves out the instructions and skills `bot-setup.py` rewrites and the credential and config folders (`.config`, `.local`, `aai-cli`) in `bots/<id>`. A Bot's database row isn't rolled back: a Bot deleted after the capture stays deleted and its restored files are removed at the next start, and a Bot created after the capture starts with no history.
- A Bot's tool calls, activity, costs, conversations and memory are its own.
- Health shows the Parent Agent's pod, and for each Bot whether the pod is serving it. If a Bot isn't running, the message suggests restarting its Parent Agent and contacting support with both names if the error returns. Members without restart access can ask someone who can manage the Parent Agent's lifecycle.

## Access

- A Bot's effective access is its own grants plus its Parent Agent's grants. Bot grants only add.
- A Member can be given access to a Bot only if they can read its Parent Agent. A Member who can no longer read the Parent Agent, because their grant was removed or its General Access went back to Restricted, no longer sees its Bots, whatever the Bots' own grants and General Access say.
- Creating a Bot needs `agent.create` in the Organization and `agent.update` on the Parent Agent. Restarting needs `agent.lifecycle.manage` on the Parent Agent.

## UI

- Opening an Agent shows the Parent Agent. A switcher in the path bar (`Organization / Parent Agent / Bot`) lists the Parent Agent, its Bots with their status, and New bot. The switcher says how many Bots the Parent Agent holds of the Bot Limit in force ("2 of 5"), and the New bot dialog which one the new Bot will be, that Bots take no place in the Agent Limit, and that they share the Parent Agent's memory (its Agent Size). Switching keeps the current tab.
- Bot pages show the Bot's own Overview, Chat, Conversations, Tasks, Memory, Tool calls, Artifacts, Playbooks, Activity, Costs and settings.
- An "Agent" menu group holds Logs, Resource usage, File sync, Restore points and Size, and always acts on the Parent Agent. Every Agent on either runtime shows it, with or without Bots.
- Home shows the Parent Agent with its Bot count.
- The UI states that Bots share one trust boundary wherever Bots are created or shared.
- The UI is the same on both runtimes, except that the New bot dialog offers Manual under an OpenClaw Parent Agent whatever the Parent Agent uses, because each OpenClaw Bot has its own command approval mode.

## Runtime upgrades

Hermes Bots rely on Hermes multiplex behaviour pinned to `v2026.8.19`: profiles served by one gateway, per-profile secret scope, terminal passthrough, and scheduled-job delivery.

OpenClaw Bots rely on OpenClaw multi-agent behaviour pinned to `2026.8.2`: explicit agent ownership, per-agent model selection, channel accounts and bindings, file secret references, the `before_tool_call` hook rewriting command parameters, the `message_sending` hook cancelling a send, and scheduled-job ownership and delivery account.

Rerun that runtime's image-level Bot tests on every upgrade.
