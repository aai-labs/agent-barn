# Communications plugins and gateway — change log

Status: Active
Epic: Communications plugin architecture
Related context: [Agents](../agents.md), [Activity and Ingest](../activity-and-ingest.md), [Runtime and Deployment](../../architecture/runtime-and-deployment.md), [gateway ownership ADR](../../adr/2026-08-22-agent-barn-owned-communications-gateway.md), [native gateway ADR](../../adr/2026-09-16-native-runtime-gateways-for-chat-platforms.md)

## Current state

- Delivered: scoped Communication Connection CRUD and strict Platform configuration/credential validation; permanent native Slack, Discord, Telegram, and Teams transport on both runtimes; authenticated Teams public relay; native transcript and health observation; Web Chat/Email durable delivery through the shared runtime protocol; permission-scoped diagnostics and content-free historical Journal/Delivery timelines; gateway Delivery retry, bounded retention, safe errors, and low-cardinality Communications metrics. Native provider sessions, replies, approvals, and schedules belong to the selected runtime; OpenClaw also exposes its native message tool for explicit sends.
- Delivered: Agent Barn Telegram ([PR #274](https://github.com/aai-labs/agent-barn/pull/274)), one Agent Barn-owned Telegram bot shared by every Organization beside bring-your-own `telegram`. Both runtimes run their native Telegram adapter behind two Agent Barn components in the Communications process: a relay that polls the bot and forwards each linked user's updates to their Agent's private webhook, and a Bot API proxy that holds the real token and lets each Agent act only on its own linked users, messages, and files. People link their own Telegram account to one Agent at a time through a one-time deep link. This is native execution with limited transport: private chats only, no command-menu changes, no incoming reactions or poll answers, and only allowlisted Bot API methods. Polling, rate limits, and the file download allow-list assume a single Communications replica.
- Delivered: Slack Bot access (Off, Open or Allowlist) works on every Agent and Bot, on Hermes and OpenClaw. On OpenClaw a bot's message never joins a turn, so one that arrives while its thread is busy is dropped, and the Agent sees it only with that thread's next turn.
- Changed: Agents are headless and no longer own a single Platform. Legacy provider configuration tables, DTO fields, routes, and provider-specific UI have been removed after their data is migrated into Communication Connections.
- In transition: chat gateway transport is fenced out; retired physical schema fields and compatibility routes remain pending cleanup. Config and deployment allowlist inputs are removed; the chart retains a hard-coded Secret fence for older replicas during rollout; transport ownership remains fixed by Platform. All four chat gateway transports, senders, and provider approval codecs are removed. Runtime assembly retires the old messaging artifacts on each start. Only an authenticated legacy `410` handler remains until the documented deployed-client cutoff; the initiated-message service/repository and execution-token issuance are removed.
- Next: tell a Telegram user when switching Agents drops messages still waiting for the previous Agent. Remove the hard-coded `COMMUNICATIONS_NATIVE_PLATFORMS` Secret fence after every application replica and background worker runs fixed ownership; obtain deployed-consumer cutoff evidence before physical schema contraction and remaining compatibility route removal. Evaluate iMessage transport constraints independently of Agent runtimes. Email supports inbound and reply, but not agent-initiated outbound; native Discord, Telegram, and Teams deliver scheduled results to their origin or configured home.
- Blockers: deployed application, runtime, UI, and Worker consumer inventories and rollout cutoff evidence remain operator verification tasks.

## Changes

### 2026-12-23 — Rules for newly saved settings; refused senders named plainly — PR #619

- Added: `PlatformPlugin.validate_submitted_settings`, a hook for a rule that must apply to settings being saved but never to stored Connections. Creating a Connection calls it; updating one calls it only when the settings differ from the stored ones. The settings model and `validate_external` also run on stored Connections, so a rule added there after Connections exist would stop their messages or mark them broken. Email is the first user: see its [changelog](../email-communications/CHANGELOG.md).
- Changed: Connection diagnostics and the Journal show the `user_denied` admission outcome as "Sender not allowed" on every Platform (an Email sender outside the allowlist, a Teams DM from someone not chosen). The API, the Journal rows and the diagnostics export keep `user_denied`.

### 2026-12-22 — Images and earlier files on OpenClaw — PR pending

- Fixed: OpenClaw Agents never saw images, from any chat platform, because the generated config didn't say their model accepts them. Now it does for models OpenRouter's catalogue or LiteLLM's model map says accept images. See [Runtime and Deployment](../../architecture/runtime-and-deployment.md#agent-runtime-assembly).
- Fixed: an OpenClaw Agent can open a file from an earlier message in its Slack channel or direct message. OpenClaw refused every such download. A file from another conversation is still refused.
- Restart an affected Agent to apply both.

### 2026-12-21 — Slack Bot access open by default — PR pending

- Changed: Open is the default Bot access for a Slack Connection, and the policy is always stored, Off included. An Agent answers any Slack bot that @mentions it in a channel it may use, unless its Connection says Off or Allowlist.
- Changed: Open Bot access no longer stops [chat grants](../chat-grants.md#only-chosen-people). A linked person can use workflows from chat on an Agent open to bots; a bot still gets no grant. Open channels and direct messages still stop them.
- Migration: `f4a61c8e27d3` gives a Connection with no stored policy Allowlist when it has Allowed bots, else Open. Restart an affected Agent to apply it. See [operations](../../guidelines/operations.md#database-migrations).

### 2026-12-18 — Slack Bot access — PR pending

- Added: `bot_policy` ("Bot access") in Slack settings: Off, Open or Allowlist, like Channel access and Direct messages. Off is the default and is not stored. Open answers any bot that @mentions the Agent; Allowlist answers only Allowed bots, and an empty list answers none. A filled list under Off or Open is kept but not used, and the form shows Allowed bots only under Allowlist.
- Changed: Open counts as letting anyone talk to the Agent, so it stops [chat grants](../chat-grants.md#only-chosen-people) for the Agent's pod, like Open channels.
- Changed: Hermes Agents answer bots according to the policy. Under Open, a sender is a bot when its message carries a `bot_id` or Hermes' Slack lookup says so. See [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating). Restart an affected Agent to apply it.
- Migration: `b7e4c19a2d58` turns a filled list into Allowlist and leaves the rest Off, so no Agent's behaviour changes on deploy. Slack `schema_version` is 3. See [operations](../../guidelines/operations.md#database-migrations).
- Changed: `openclaw-base` 0.7.11. On OpenClaw, a bot's "stop" no longer cuts off the running turn in its thread, and a bot's `/approve` no longer reaches approval: both go on to the plugin hooks like any other message. A person's are unchanged.
- Changed: OpenClaw Agents answer bots according to the policy, through the new `agentbarn-slack-access` OpenClaw plugin and a start-time patch of `@openclaw/slack`'s room check. Every OpenClaw Agent with Slack now looks up new senders with Slack's `users.info` and, under Off too, ignores a bot that posts without a `bot_id`, which it used to answer as a person. Restart an affected Agent to apply it. See [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating).
- Changed: on OpenClaw, a bot's message never joins a running turn, so it can't act as the person who started it. One that arrives while its thread has a turn running is dropped, because holding it would hold up the whole channel. A bot can still answer a question its own turn asked.
- Changed: Hermes Bots can use Bot access and Allowed bots too, so the API and form offer both everywhere. Each Bot profile's copy of `agentbarn-slack-access` reads its own policy and ingest identity from its profile's `.env` and acts only on its own Slack adapter; the Parent Agent's copy no longer is the only one that handles bots.
- Changed: OpenClaw Bots can use Bot access and Allowed bots. Each Bot answers other bots by its own policy, and checks, pauses and looks up senders with its own keys, apart from its Parent Agent.
- Changed: on OpenClaw, a failed Slack lookup of a sender isn't repeated for a minute, so a slow or rate-limited Slack doesn't hold up each of that sender's messages for up to 5 seconds.
- Changed: OpenClaw Agents run the bot conversation check and pause like Hermes Agents, and the next turn in a thread gets the bot messages the Agent didn't answer there. While a check runs, for up to 15 seconds, the channel's other Slack messages wait, because OpenClaw handles a channel's messages one at a time.

### 2026-12-17 — Allowed bots for Slack — [PR #558](https://github.com/aai-labs/agent-barn/pull/558)

- Added: `allowed_bot_ids` ("Allowed bots") in Slack settings, the user IDs of other Slack bots an Agent may answer. A bot ID (`B…`) is refused. An empty list is not stored, so a release without the setting can still read the Connection; one with a filled list cannot.
- Added: OpenClaw Agents and Bots can't use it. The API refuses a filled list on create and update, and the form leaves the field out.
- Added: the `bots` directory kind for Slack, which lists only active bot users. The form's Browse button on Allowed bots uses it, before and after the Connection is saved.
- Added: Hermes Agents answer an allowed bot that @mentions them in a channel, and pause when bots get stuck there until a person writes in the bots' thread. See [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating). Restart an affected Agent to apply it; no base-image rebuild is needed.
- Added: an allowed bot's message waits for the thread to be free and gets a turn of its own, so it never runs inside a person's turn or under their identity. A bot can answer a question the Agent asked in that bot's own turn. With its next message in a thread, the Agent also gets what it left unread there: bot messages it didn't answer and what people wrote before them.
- Added: `POST /ingest/v1/agents/{agent_id}/bot-conversation/check` asks the Platform's decision model whether a conversation with other bots is making progress, finished or stuck. See [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating).
- Added: before answering a bot's second and later messages, the Agent asks that check. It stays silent when the conversation is finished, and pauses when it is stuck, after 10 failed checks in a row, or after 100 bot messages.
- Evidence: 60 hand-labelled conversations went through LiteLLM's `/v1/systemone` with jev-1.14 and gpt-6-luna-decisions, including ones of up to 29 messages, three bots, text telling the model what to answer, and German, Spanish and Lithuanian. The first wording got all of them right on both, after we corrected one example we had labelled wrong, so it was not tuned; 16 of them were kept back and scored once at the end. We wrote the conversations ourselves, so real ones will be harder. A check cost about $0.00003 (jev) to $0.00004 (OpenAI) and took 0.3–0.4 s at the median; the largest request allowed cost $0.0006 to $0.0013.
- Changed: the check also gets each message's thread, and an alert that opens a new thread counts as a new event. Before that, jev-1.14 called the same alert in separate threads stuck, already at the third one, which would pause every bot in the channel.
- Evidence: the wording with threads still gets the 60 conversations right on both models. On 16 more we wrote, 15 of them across threads, jev-1.14 went from 10 right to 15 and gpt-6-luna-decisions from 13 to 14. We tuned the wording on 10 of those 16. Both models still answer repeated "deploy finished" notes, and gpt-6-luna-decisions missed one loop across threads, which then ends at 100 bot messages.
- Evidence: on the pinned Hermes image with a stand-in model, real turns in two channels at once gave every reply its own channel and thread in the `post_llm_call` hook.
- Fixed: `agentbarn-slack-access` and `agentbarn-slack-compat` changed a copy of Hermes' Slack adapter that the gateway doesn't run. Allowed bots, pauses and the bot conversation check had no effect, and private channels with `G…` IDs were refused. A first try in a real Slack workspace showed it. Both plugins now change the adapter the gateway runs.
- Changed: Slack stays off when the `agentbarn-slack-access` rules aren't active on that adapter. See [Runtime and Deployment](../../architecture/runtime-and-deployment.md).

### 2026-12-14 — AF-510 — Approval prompts in the Journal — PR pending

- Added: the `approval_requested` and `approval_answered` Journal stages. The Hermes observer already reported both when a native Connection's turn asked someone to approve a command and got an answer, and the API dropped them as unknown; they now join that inbound message's Delivery timeline, so approval prompts can be counted per Agent. Web Chat approvals were already stored with their reply. OpenClaw runs commands without asking, so it reports neither. The Journal's stage filter offers both.

### 2026-12-08 — Lease renewal reports a cancelled turn — PR pending

- Changed: `POST /communications/v1/agents/{agent_id}/deliveries/{delivery_id}/renew` answers `200` with `{"cancel_requested": bool}` instead of `204`, so a runtime that missed a cancellation signal finds it on its next renewal. Adapters already running ignore the body. See [Web Chat change log](../web-chat/CHANGELOG.md).
- Changed: the runtime adapter renews its claim on OpenClaw turns too, and renews every in-flight claim as soon as its control stream reconnects.

### 2026-12-07 — Scheduled runs looked for the retired message client — PR pending

- Fixed: a Hermes Scrum Master Agent's scheduled run, told by its template to message a stakeholder, reported that it could not find an `agentbarn-message` command to post with. Hermes gives Agents no send tool and disables its `messaging` toolset in cron runs, and the retired client was what the Agent remembered. The appended Scheduled runs policy now says that when a run has no tool for sending a message there is nothing to look for: the message is the final response, delivered to the job's destination, with no mention of the missing tool. Runs that do have a send tool, such as OpenClaw's message tool, keep using it.
- Fixed: on Hermes, a cron run whose job has no `workdir` loads SOUL.md but skips `/workspace/AGENTS.md`, so none of the Scheduled runs policy, including the `NO_REPLY` rule, reached the runs it was written for. Hermes SOUL.md now carries that policy too. Bots already merge AGENTS.md into their SOUL.md, so they see it twice.
- Limits: Agents pick this up on their next restart, when AGENTS.md and SOUL.md are rewritten. A stakeholder ping from a Hermes cron run goes to the job's destination, not to the person directly.

### 2026-11-30 — WhatsApp Link phone could save a link with empty credentials — PR pending

- Fixed: on Hermes, the bridge's pairing mode exited on a fixed 2-second timer after the phone linked, and WhatsApp's first sync rewrites `creds.json` at about that time. Node truncates the file before writing it, so the exit could leave it empty. Link phone still reported the phone as linked, and after the restart the adapter started unlinked and waited on a QR code nobody saw, timing out every reconnect. `hermes-base` 0.2.14 patches the bridge to wait for its pending credential and signal key writes before exiting.
- Fixed: Link phone now swaps in a new session only when its `creds.json` names the linked device. Otherwise it keeps the current session and reports that the link could not be saved, asking the person to remove the new device from Linked devices on the phone and link again.
- Limits: Agents already showing this need the phone linked again. Hermes Agents pick up the bridge patch when they restart onto the new image.

### 2026-11-26 — AF-479 — Replace one Connection credential at a time — PR pending

- Fixed: editing a Connection with only some credential fields filled in, such as a new Slack bot token alone, replaced the stored credentials as a whole and failed because the other fields were missing. Blank fields now keep their stored values, as the edit form says. Credentials that can no longer be decrypted can still be replaced by filling in every field.
- Fixed: configuration errors now omit the raw inputs from Pydantic's validation output, which could include submitted credentials.

### 2026-11-25 — AF-483 — WhatsApp Connections for Hermes and OpenClaw Agents — PR pending

- Added: a `whatsapp` Platform Plugin. It links the Agent as a WhatsApp Web device of one phone number through Hermes' bundled Baileys bridge, not Meta's WhatsApp Business (Cloud) API, so the Connection holds no credentials. Settings: **Direct messages** (`off`, `open`, `allowlist`; default `allowlist`), **Allowed numbers** (international numbers with the country code, stored as digits only), **Group access** (`off`, `open`, `allowlist`; default `off`), **Allowed groups** (JIDs ending in `@g.us`), and **Require @mention** for groups (default on). Unknown senders get no reply: Hermes' pairing-code handshake is never used.
- Added: **Link phone** on a saved WhatsApp Connection of a running Agent. `POST …/connections/{id}/whatsapp-pairing` runs the bridge's `--pair-only --pair-json` mode in the Agent's own pod and streams `qr`, `connected` (with the linked number), then `linked`, `expired` or `error` as server-sent events; the dashboard renders the rotating QR code and then offers to restart the Agent, which starts the bridge on the new session. It needs `agent.update` and `agent.secret.manage`, like setting a Connection's credentials. The linked device's keys stay on the Agent's PVC under `platforms/whatsapp/session`; Agent Barn sees only the short-lived QR payload and the number. A pairing attempt writes to a staging directory and replaces the session only once the phone is linked, stopping a bridge still running on the old session first (checked by its command line, since a PID file can outlive its process). It links into Hermes' legacy `whatsapp/session` when that still holds files, as the adapter does. One attempt runs at a time per Agent: a new attempt ends an earlier one, whose browser has usually gone, instead of waiting for it. Each stops after 150 seconds, and the API ends the stream after 210 seconds and drops output lines over 1 MB whatever the pod does.
- Added: **Mode**. `bot` (default) answers people who message the linked number, under the access settings. `self_chat` runs the bridge in Hermes' self-chat mode: the Agent answers only the linked number's owner in their own Message yourself chat and ignores everyone else, so a person can use their own number; its replies start with 🤖 so they stand apart from the owner's messages, and the access settings are ignored.
- Added: OpenClaw Agents get WhatsApp too, through the `@openclaw/whatsapp` plugin, which `start.sh` installs when the Agent has a WhatsApp Connection. The Connection maps onto `channels.whatsapp`; Self Chat sets `selfChatMode` and a 🤖 `responsePrefix`. Link phone drives the gateway's own `web.login.start`/`web.login.wait` methods and streams `qr_image` events carrying the PNG QR code it renders, which the API passes on only as a `data:image/png;base64,` URL. When a phone is linked, the gateway says so instead of offering a QR, and the stream reports `already_linked` with its number; the dashboard asks before calling again with `replace=true`, which logs that phone out. On Hermes the current phone stays linked until the new one is, so it needs no confirmation. OpenClaw starts the channel as soon as the phone links, so its dashboard offers Done rather than a restart.
- Added: each WhatsApp Connection card says how to reach the Agent. In Bot mode it summarises who may write (direct messages, groups and the mention rule) and that direct messages typed on the linked phone itself are ignored; in Self Chat it explains the Message yourself chat and the 🤖 marker. A Bot's WhatsApp tile is disabled with the reason, and the API's refusal says it too.
- Added: until the phone is linked, Hermes reports the Connection's error code as `whatsapp_not_paired`, and the Connection card says no phone is linked yet.
- Limits: Bots are refused on both runtimes, because one linked phone serves the whole Agent pod; add WhatsApp to the Parent Agent. OpenClaw does not report whether a phone is linked until Link phone asks, so its card always offers Link phone. WhatsApp may restrict numbers that send bulk or unsolicited messages through a linked device, so use a dedicated number and answer people who write first. WhatsApp unlinks a device whose phone stays offline for about two weeks; link again then. Retiring the Connection leaves the session on the PVC, so a later WhatsApp Connection on the same Agent answers as that number until it is linked again. Hermes Agents need the new `hermes-base` image, which bakes in the bridge's npm dependencies; OpenClaw Agents install the plugin from npm when they start. Agents pick up a Connection when they restart. No migration is needed.

### 2026-11-23 — Custom Slack server for Hermes Slack Connections — PR pending

- Added: the Connection picker offers **Custom Slack** beside Slack on Hermes Agents that are not Bots. It opens a short form (server address, the administrator-issued tokens, and Slack's settings folded under one row) without the Slack-app steps or manifest, and saved Connections show a Custom Slack label with the server's host. It is the same Slack Connection, so an Agent has Slack or Custom Slack, and the plain Slack form never shows the server address.
- Added: Slack Connections have an optional **Custom Slack server** setting (`api_url`), the Slack API address of a self-hosted chat that implements Slack's bot API with Socket Mode, such as a client's Slawk-based chat. Empty means Slack itself. It must be a plain `https` URL that is not on `slack.com`, and it is stored with a trailing slash. An empty server is not stored at all, so a release without the setting can still read every Slack Connection after a rollback. The setup checks, directory suggestions and default-target resolution call that server, pinned to its checked public addresses, and the directory cache is kept per server.
- Added: on Hermes, the setting enables the `agentbarn-slack-compat` runtime plugin. It sends Slack API calls that carry this Connection's bot or app token to the server, so the Web API, Socket Mode handshake and standalone scheduled sends reach it, and it trusts that host for file downloads with this Connection's bot token only. Hermes keeps treating the Connection as Slack, so threads, scheduled delivery, approvals and the Slack access plugin behave as they do on Slack.
- Limits: Hermes Agents only. OpenClaw Agents and Bots are refused, because the plugin is configured for the whole Hermes process. An Agent uses Slack or one Custom Slack server, as it has at most one Slack Connection. Agents pick up the setting when they restart; no image rebuild or migration is needed.

### 2026-11-18 — AF-458 — Hermes observer keeps the gateway's lock on state.db — PR pending

- Fixed: the Hermes `agentbarn-observer` plugin polled `state.db` through a SQLite connection Hermes could not see. When a turn or cron run opened Hermes's session store during a poll, Hermes read the file header as a plain file, and closing it cancelled the gateway's POSIX lock on `state.db` until the pod restarted. The next process to open and close `state.db`, such as the Agent querying its own history with `sqlite3`, then deleted the WAL under the running gateway, which lost committed writes and corrupted the database. The observer now opens `state.db` through Hermes's connection registry and closes it after each poll. Running Hermes Agents show an update until they restart, and the restart also restores a lock that was already lost. The runtime configuration digest changes.

### 2026-11-07 — MDP-118 — OpenClaw guard decides per run; no auto-threads beside listen-in — PR pending

- Fixed: the OpenClaw listen-in guard decided from a per-session queue of dispatched messages, so a mention steered into a running turn, or a command, left a stale entry that shifted every later turn: unmentioned chatter could reach `exec` and a mention could lose its tools. It now decides per run from OpenClaw's room-event marker in the run's own messages.
- Changed: an OpenClaw Agent with listen-in rooms no longer auto-threads its other Discord channels. OpenClaw skips the mention requirement in threads it auto-created, so an untagged follow-up there became a room event, with limited tools and possible silence. Those channels now reply in place, and follow-ups need a mention.

### 2026-11-03 — MDP-118 — Limit tools on unmentioned OpenClaw turns — PR pending

- Added: the `agentbarn-listen-in` OpenClaw plugin limits unmentioned room-event turns to posting and web lookups. Mentions keep every tool. It is enabled with room events, on Agents with native Slack, Discord, or Telegram.
- Changed: the listen-in rules tell the Agent never to answer an @mention with silence. The runtime configuration digest changes.

### 2026-10-29 — MDP-118 — OpenClaw transcripts keep reply threads and names — PR pending

- Fixed: OpenClaw transcripts now record sender and channel names, which OpenClaw reports under the message hook's `metadata`; they were always empty. A reply in the same session as an inbound message is recorded under that message's channel ID and thread, so Conversations shows it inside the thread. OpenClaw's `message_sent` hook carries no thread, and a message-tool send names the channel as the model typed it, so a listen-in reply previously opened a second channel such as `c0b3k981aak` beside `C0B3K981AAK`. A reply sent to another channel keeps its own target. Already-recorded rows are not repaired.

### 2026-11-03 — MDP-118 — Hermes listen-in

- Changed: Listen-in channels and groups now apply to Hermes Agents. The settings descriptions no longer say OpenClaw only, and they note that on Hermes Verbose mode is off for that platform and new messages wait for the running turn.
- Added: `listen-in-check.py` removes a Hermes Agent's listen-in rooms at start if the guard plugin can't load, so it falls back to mentions.

### 2026-10-29 — MDP-118 — Telegram listen-in groups — PR pending

- Added: Telegram Connections offer **Listen-in groups**, numeric group IDs that must also be Allowed groups under an allowlist. On OpenClaw each gets its own `groups` entry next to `"*"` or the allowed groups; Hermes ignores the list. Setup guidance says listen-in groups need privacy mode disabled or the bot made an administrator, so it sees every message.

### 2026-10-29 — MDP-118 — Discord listen-in channels — PR pending

- Added: Discord Connections offer **Listen-in channels**, browsed per server like Allowed channels. When Allowed channels is set, they must be in it. On OpenClaw a listen-in channel gets its own entry next to the guild's `"*"` or allowed-channel entries, and threads inherit it; Hermes ignores the list.

### 2026-10-29 — MDP-118 — Slack listen-in channels — PR pending

- Added: Slack Connections offer **Listen-in channels**, a list of channel IDs that must also be Allowed channels under an allowlist. On OpenClaw the Agent reads every message there without a mention and posts only when it has something useful to add; Hermes ignores the list. The Connection form browses Slack channels for it, as it does for Allowed channels.
- Changed: every OpenClaw Agent's config sets `messages.groupChat.unmentionedInbound` explicitly: `room_event` with native Slack, Discord, or Telegram, otherwise `user_request`. The runtime configuration digest changes, so running OpenClaw Agents report an update. See [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating).

### 2026-11-06 — MDP-118 — Discord keeps Require @mention — PR pending

- Kept: Discord Connections keep **Require @mention** (on by default), which an earlier MDP-118 change had removed before it shipped. Listen-in channels ignore it. Migration `16ac819db080` no longer changes stored settings, so saved values survive; development databases that already ran its earlier version fall back to on. The Discord schema stays at version 2.
- Added: on an OpenClaw Agent, saving a Connection is refused while Discord's Require @mention is off and any enabled Connection lists listen-in rooms, because OpenClaw applies one rule for unmentioned messages to the whole Agent. Hermes Agents allow it.
- Changed: OpenClaw sets `messages.groupChat.unmentionedInbound` to `room_event` only when the Agent has a listen-in room, so Require @mention off makes it answer every message. The runtime configuration digest changes.
### 2026-10-29 — Separate native Hermes Slack channel and DM access — [PR #275](https://github.com/aai-labs/agent-barn/pull/275)

- Fixed: a Slack Connection with open channel access and a DM sender allowlist
  no longer rejects channel mentions from users outside that DM list. An empty
  DM allowlist closes DMs without closing channels; an empty channel allowlist
  closes channels without closing permitted DMs.
- Changed: the ConfigMap-shipped `agentbarn-slack-access` runtime plugin enforces
  the Connection policy at Hermes' early authorization seam, before attachment
  fetching. Native mention and thread controls continue to apply. See
  [runtime admission](../../architecture/runtime-and-deployment.md#mention-gating).
- Verified: the real-image regression fails on the previous projection and
  covers open, closed, populated, and empty allowlists through Slack message intake,
  and verifies thread-history trust tags against the channel policy.
- Fixed: native Hermes Slack rejects group DMs for incoming messages and approval,
  slash-confirm, and clarification buttons. Legacy private channels retain their
  channel policy after Slack metadata confirms they are not group DMs; failed
  or inconclusive metadata lookups deny access.
- Fixed: the generated Slack manifest enables a writable Messages tab again.
- Operations: before restarting, review existing Slack Connections with Channel
  access set to Allowlist and no allowed channels (the default). Hermes formerly
  treated that empty list as unrestricted when the DM sender gate admitted the
  user; after restart it admits no channel messages. Select Open to retain access
  to every channel the bot is in, or populate the allowed channels to restrict it.
  Deploy the API and restart affected Agents. Existing Slack apps
  must also enable Messages Tab and untick read-only under Slack app settings →
  App Home, or re-paste the updated manifest. Restarting does not update the
  installed Slack app. Apply the current migration head before deploying; no
  base-image change is required.

### 2026-10-16 — Keep a Teams app across re-created Connections — PR pending

- Fixed: a Teams app package's manifest `id` now derives from the organization's first Connection for the same Microsoft App ID, including retired ones, instead of from the current Connection. Re-creating a Connection for a bot previously produced a second Teams app for that bot. Once both reached the org catalogue, Teams reported "Invalid Bot" on the new one, even though the bot was healthy.
- Fixed: the package `version` increases with every download (`1.0.<unix seconds>`). It was fixed at `1.0.1`, so Teams Admin Center could not accept a re-downloaded package as an update.
- Changed: Teams stores the App ID as the Connection's external identity even when `SKIP_TEAMS_TOKEN_VALIDATION` skips the credential check, so packages key on the bot in every environment. The post-setup guidance explains that reconnecting an existing bot only needs its messaging endpoint updated, and that a new package should replace the installed app, not be added beside it.
- Follow-up: the webhook URL still contains the Connection ID, so re-creating a Connection still requires updating the Azure Bot's messaging endpoint.

### 2026-10-15 — Telegram link events for product analytics (AF-374)

- Added: spending a link token stages `telegram.account.linked` in the same transaction as the link, and `telegram.account.unlinked` with `reason: "relinked"` for a link it replaces. Each event is in its link's own Organization, with the Membership that issued the link as actor. Payloads carry Organization, Agent, Connection and link ids only, never the Telegram user id or username. `AgentBarnTelegramService.consume_link_token` enqueues the deliveries after commit; the outbox reconciler picks up any it could not. See [Product analytics](../product-analytics.md).
- Added: every other way a link ends also stages `telegram.account.unlinked` in the ending transaction, only when a link actually ended:
  - `user_removed`: the web app's unlink, attributed to the clicking user
  - `blocked_bot`: a `my_chat_member` "kicked" update, or Telegram refusing a proxied send because the user blocked the bot
  - `access_lost`: the linking Member lost `agent.update`, seen by the poller, the forwarder, or the proxy

  `end_active_link` and `end_link_for_connection` now take a `reason` and return the staged delivery ids. `unlink_in_scope` takes the actor and returns them, or `None` when no link was found.
- Added: `agentbarn_telegram_link.first_message_at` (migration `a78bcde4b918`). Existing links are set to their `created_at`.
  - `queue_update` takes `first_message_link_id` and returns staged delivery ids. When given an active link whose `first_message_at` is null, it sets the column and stages `telegram.first_message.received`.
  - The processor passes it for a new message only, not for an edit or a button press.

### 2026-10-09 — Spend-limit notice on native chat — [PR #284](https://github.com/aai-labs/agent-barn/pull/284)

- Corrected: native Slack, Discord, Telegram, and Teams no longer show OpenClaw's "top up your API key" billing text when a model spend limit is reached. Both runtimes' in-pod LLM proxies answer a refused chat completion with the spend-limit notice as an ordinary assistant reply (JSON or SSE, matching the request), which the native gateway posts. Other refused endpoints keep the terminal `402`.
- Preserved: Web Chat and Email still show the notice as a terminal `SPEND_LIMIT_REACHED` failure under the message. The runtime adapter treats a turn during which the proxy recorded the refusal as that failure even when the runtime ended it with the notice, and does not post the notice as an Agent reply.
- Rollout: the proxies and adapter ship in the Agent ConfigMap, so restart Agents to apply; no runtime image change. See [Costs](../costs.md#runtime-limit-management).

### 2026-10-09 — One silence marker for scheduled runs — [PR #283](https://github.com/aai-labs/agent-barn/pull/283)

- Corrected: the appended Scheduled runs policy now requires exactly `NO_REPLY` for an empty scheduled run. It previously listed `[SILENT]`, `SILENT`, `NO_REPLY`, `NO REPLY`, and `HEARTBEAT_OK` as interchangeable, but OpenClaw 2026.8 suppresses only `NO_REPLY` (and `HEARTBEAT_OK`) and posted `[SILENT]` verbatim, while Hermes suppresses `[SILENT]`/`SILENT`/`NO_REPLY`/`NO REPLY` but not `HEARTBEAT_OK`. The rule now overrides any marker a template names for scheduled runs.
- Follow-up: the built-in templates still name `HEARTBEAT_OK` for cron work. The seeder only bootstraps missing lineages, so existing environments need Platform Administrators to publish new template versions; the policy override applies to every Agent on its next start.

### 2026-10-06 — Add the Agent Barn Telegram Platform (AF-367) — [PR #274](https://github.com/aai-labs/agent-barn/pull/274)

- Added: `agentbarn_telegram`, a Platform for Telegram through Agent Barn's own bot, shared by every Organization, beside bring-your-own `telegram`. A Connection needs no settings or credentials and reports the shared bot's `@username` as its external identity. The Platform declares no gateway capabilities, so the supervisor never polls it and no Communication Deliveries are created for it; the runtimes' own Telegram adapters carry its traffic.
- Added: `AGENTBARN_TELEGRAM_BOT_TOKEN` and `AGENTBARN_TELEGRAM_BOT_USERNAME`. The Platform is offered in the catalogue, and accepted on create, only when both are set. It stays registered either way, so existing Connections remain readable after the bot is unconfigured. `PlatformPlugin.is_offered()` is the generic seam for this.
- Added: `agentbarn_telegram_connection_secret` (migration `164fb0fb6c2c`): each Agent Barn Telegram Connection's random root secret, stored encrypted, from which its Agent's stand-in token and webhook secret are derived. It replaces the retired Connection driver key. The Agent's first start with the Connection creates it and later starts reuse it; the proxy and relay only read it, so a Connection whose Agent has not started with it is refused by the proxy and its queued updates wait as for a starting pod. Deleting the Connection deletes it.
- Changed: an Agent may hold at most one active Telegram-type Connection, either `telegram` or `agentbarn_telegram`, enforced by `uq_communication_connection_active_telegram` (migration `d7aaf4231438`), because a runtime runs one Telegram adapter. A bring-your-own `telegram` Connection is refused when its token is for the deployment's shared bot (same bot id, even after a token revoke), since Telegram allows one consumer per bot.
- Added: `agentbarn_telegram_link` and `agentbarn_telegram_link_token` (migration `e91e4d921140`). A link ties one Telegram user to one Agent's Connection and records the issuing Membership; removing that Member, the Connection, or the Agent removes it. A Telegram user holds at most one active link (`uq_agentbarn_telegram_link_active_user`); spending a token for another Agent ends the previous link. Tokens are single-use, expire, store only a SHA-256 hash, and are refused once their Connection is retired or disabled.
- Added: Telegram account linking routes under `/organizations/{organization_id}/agents/{agent_id}/connections/{connection_id}/`. `POST telegram-link-tokens` returns a `https://t.me/<bot>?start=<token>` deep link valid for ten minutes; the raw token appears only in that response. `GET telegram-link-tokens/{token_id}` reports `waiting`, `linked` (with the Telegram `@username`), or `expired` for the setup screen to poll. `GET telegram-links` lists active linked accounts and `DELETE telegram-links/{link_id}` unlinks one. Issuing, polling, and unlinking require `agent.update`; listing requires Agent visibility. Links are issued only for enabled Agent Barn Telegram Connections while the shared bot is configured. `AgentBarnTelegramService.consume_link_token` is the entry point the bot's `/start` handler will call.
- Added: the Communications process polls the shared bot (`AgentBarnTelegramIngress`) whenever it is configured. A single-row lease (`agentbarn_telegram_ingress_lease`, migration `fcdc690dbf31`) keeps polling to one replica, as Telegram allows one consumer per bot. Each batch of private-chat messages, edits, button presses, and block/unblock events is stored in `agentbarn_telegram_update` before the next poll confirms it to Telegram, and `update_id` uniqueness makes re-delivered updates no-ops. Message content is held only until the update is settled, and settled rows are purged after seven days. Processing runs in chunks that each renew the lease first, so a long pass stops rather than overlap a replica that took over; a batch stored just as the lease was lost is processed by the new holder. Run a single Communications replica: the rate limits and the per-Connection file allow-list are kept per process, and a restart forgets the allow-list, so a runtime must call `getFile` again (downloads fail closed with 404).
- Added: the polling replica forwards queued updates to each Agent's own Telegram webhook (`AgentBarnTelegramForwarder`) at `AGENTBARN_TELEGRAM_RUNTIME_WEBHOOK_URL` (default `http://agent-{agent_id}.{namespace}.svc.cluster.local:8443/telegram`), unchanged, with an `X-Telegram-Bot-Api-Secret-Token` derived from the Connection's secret (`runtime_webhook_secret`). Each Telegram user's updates go out oldest first; a failed one holds back only that user's later updates. Users are delivered on parallel workers, one user per worker and at most ten updates per user per pass, and only while the replica still holds the lease, with a short connect timeout, so an Agent that hangs delays only its own users; due heads are chosen in the database, longest-waiting first. Before each delivery the sender's link and the linking Member's `agent.update` are checked again: messages held for someone since unlinked, switched, or no longer authorised are dropped rather than delivered. A running Agent that is unreachable or not yet serving (connection errors, 502/503/504) is retried with backoff, and after ten seconds the user is told once that it is waking up; an Agent that refuses an update is retried without that note, and after five refusals the update is dropped and the user told it was not delivered, so a message the Agent will never accept does not hold back their later ones for a day. Refusals are counted apart from unreachable attempts (`rejected_count`, migration `85f51aa260cb`). A stopped or failed Agent is not contacted and the user is told once that it is offline. Updates waiting over 24 hours are dropped with one note per user that says how many were not delivered, and updates whose Connection is no longer in use are dropped silently. Forwarded and dropped updates keep no content.
- Added: the Telegram Bot API proxy Agents on Agent Barn Telegram call instead of Telegram (`AgentBarnTelegramProxy`), at `/communications/v1/telegram/{connection_id}/bot<token>/<method>` on the Communications service. The token is a per-Connection stand-in (`runtime_api_token`): the real bot's numeric id plus a secret derived from the Connection's secret; the real token never reaches an Agent. `getMe` returns the real bot (cached); `setWebhook`, `deleteWebhook`, `getWebhookInfo`, bot-wide command, name, description and menu changes, `logOut`, and `close` are answered locally as successes so no Agent can change the shared bot. Sends, edits, deletes, reactions, typing, copies, forwards, and pins reach Telegram only when every `chat_id` and `from_chat_id` is a user linked to that Connection by a Member who still holds `agent.update` on its Agent. That Member is checked again on every call, so scheduled sends stop as soon as they lose access, and losing it ends the link. Every message the call names (`message_id`, `message_ids`, a forwarding source, a reply or quote target, an unpin, which must name its message) and every file id it reuses must belong to the Connection, or the call is refused with 403 before Telegram is called; URLs and uploads are not checked. `getFile` is forwarded only for file ids the Connection owns, and `answerCallbackQuery` as it is; every other method, including `getUpdates`, is refused with 403. The stand-in token is checked before the request body is read, and a body is refused with 413 as soon as it passes 1 MB, or 51 MB for a multipart upload (Telegram accepts 50 MB files), whether or not it declares a Content-Length. Each call is read strictly, once: JSON, form, multipart, or query string, with exactly one value per parameter; duplicate keys, a parameter in both the query and the body, and unknown or missing content types are refused with 400. Telegram receives a request rebuilt from those checked values, never the bytes the Agent sent, so the check and the forwarded call cannot disagree. A `reply_parameters.chat_id` must also name a linked user, since a reply can quote another chat the shared bot is in; when sent as JSON text it is read with the same duplicate-key refusal as the body and forwarded re-serialised, and chat ids must be plain ASCII digits. `business_connection_id` is refused. Blocking work runs off the event loop, so one slow call does not stall other Agents or the poller. Telegram's "bot was blocked by the user" ends that user's link. The access log redacts stand-in tokens from request paths.
- Added: `agentbarn_telegram_message` and `agentbarn_telegram_file` (migration `dfcfdf34eefa`) record which Connection owns each shared-bot message and file id. A user's chat with the shared bot outlives their link to any one Agent, so the chat being linked does not make every message in it the current Agent's. Inbound messages and the files they carry are recorded when they are queued for an Agent, and outbound ones when Telegram reports them sent through the proxy, so a send that completes after the user switched still belongs to the Agent that made it. Switching back to an earlier Agent restores that Agent's own messages and no others. Deleting the Connection deletes its rows.
- Added: `/communications/v1/telegram/{connection_id}/file/bot<token>/<file_path>` downloads files users sent, from Telegram's file area with the real token, so runtimes configured with this root as their file base can read photos and documents. A Connection may download only a file path the proxy returned to that same Connection from `getFile` within the last hour, because every Organization shares the bot's file area; only plain `dir/name.ext` paths are fetched, so no path can reach the Bot API through it. Telegram's public file limit of 20 MB applies.
- Added: rate limits on the proxy's chat calls, so Agents together stay under Telegram's per-bot limit and one Organization cannot use up the shared bot: `AGENTBARN_TELEGRAM_BOT_RATE_PER_SECOND` (default 25) across all Agents and `AGENTBARN_TELEGRAM_ORGANIZATION_RATE_PER_SECOND` (default 5) per Organization. A call over budget gets Telegram's own 429 shape with a short `retry_after`, which both runtimes' adapters honour; a typing indicator over budget is skipped and reported as sent. `getMe`, button answers, and file lookups are not limited. The bot's own messages (link confirmations, sign-up replies, delivery notices) draw on the same bot-wide budget, are tried once without sleeping retries, and courtesy replies are skipped while the budget is spent. The budgets are per process, which holds while one Communications replica polls and proxies.
- Added: Agents with an enabled Agent Barn Telegram Connection run their runtime's own Telegram adapter against the proxy, on Hermes and OpenClaw alike, as a native Platform (`agentbarn_telegram` is `native` in `transport.py`). Hermes gets `platforms.telegram.extra.base_url`/`base_file_url` and `TELEGRAM_WEBHOOK_*`; OpenClaw gets `channels.telegram.apiRoot` and `webhookUrl`/`webhookHost`/`webhookPort`/`webhookPath`, with `webhookSecret` resolved from the Secret so it never sits in `openclaw.json`. Both receive only the stand-in token; DMs are open because linking already admitted the sender, and groups are closed. The Agent's Service exposes the private `tg-webhook` port 8443 only then, and AGENTS.md explains file attachments as for other native adapters. Agent reads list `agentbarn_telegram` among runtime-owned platforms, so the dashboard restarts a running Agent after its Agent Barn Telegram Connection changes. Native Telegram journal, health, and transcript events fall back to the Agent's Agent Barn Telegram Connection. Locally, `make forward-telegram AGENT=<id>` bridges the Communications process to an Agent's webhook in k3d.
- Added: an Agent Barn Telegram Connection's card in the Agent's communication settings lists linked Telegram accounts and, for Members with `agent.update`, offers **Connect Telegram**: a one-time **Open in Telegram** link with a copy button, a waiting state that turns into "Linked as @username" when the person presses Start, a fresh link once one expires, and **Unlink** behind a confirmation. A turned-off Connection asks to be turned on first; viewers see the list only. A failed unlink or a list that cannot load is reported in place. The card appears for any platform declaring the new `account_linking` capability.
- Fixed: the Communications deployment now sets `K8S_NAMESPACE` to its release namespace, like the API deployment. Agent webhook URLs it builds (Agent Barn Telegram forwarding, Teams runtime webhooks) name the Agents' namespace, and the `agent-farm` default sent a staging pod's deliveries to the prod namespace.
- Fixed (found in live testing on k3d with a real bot, both runtimes): bot-token redaction now also matches the percent-encoded colon (`%3A`) runtimes send, and redacts inside log arguments instead of flattening them, which had broken uvicorn's access-log formatter. Cleared update content is stored as SQL `NULL` (`none_as_null`) rather than a JSON `null`.
- Added: the polling replica processes stored updates in Telegram's order (`AgentBarnTelegramUpdateProcessor`). `/start <token>` from a deep link links the account and greets the user, or says they switched Agents, or asks for a fresh link when it expired or was already used. Those requests for a fresh link are courtesies, sent at most once a minute per user and skipped while the bot's budget is spent, so anyone sending made-up tokens cannot crowd out real link confirmations. A linked user's private messages, edits, and button presses are queued for their Agent while the Member who linked them still holds `agent.update` on it; otherwise the link ends. A button press on a message the current Agent does not own (one an earlier Agent sent) is answered "This button is no longer active." and not forwarded, an edit of such a message is dropped, and a reply to or pin of one reaches the Agent without the quoted message. Anyone else gets a reply pointing to sign-up and reaches no Agent. Blocking the bot ends the user's link. Group messages are ignored without a reply. Settled updates drop their content. Someone who is not linked hears how to sign up at most once every ten minutes. An update that fails processing is retried with backoff (2 seconds, doubling to at most 60), holding back that user's later updates so their order is kept, and is given up after five attempts. Each update records its sender when stored, and each batch skips senders who are backing off, so one user's failing backlog never holds up anyone else's updates within a pass. `AgentAuthorization.membership_has_permission` answers the access re-check outside a request, resolving the Membership exactly as a signed-in request does.
- Security: Telegram bot tokens are redacted from `httpx` request logs for every Telegram poller, and a failed shared-bot poll is reported without its URL. The test suite forces the shared-bot variables empty so a developer's real bot in `.env` is never polled by tests.

### 2026-10-07 — Reserve new runtime image versions — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Versioned: Hermes `0.2.7` and OpenClaw `0.7.4` give the cleanup builds fresh immutable image tags. Hermes removes the installed completion bridge patch; both runtime versions advance for the requested rollout.
- Verified: the version files contain valid patch increments and runtime build/deployment workflows read them directly. Runtime source is unchanged from the tested staging merge; image publication remains a CI/release step.

### 2026-10-07 — Merge staging memory and dashboard compatibility — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Preserved: staging `2329f77c` Agent Memory, resource-usage, KPI, and team-card behavior alongside fixed native transport ownership and bridge retirement. Runtime startup keeps memory readiness without restoring spool drains or completion capture.
- Reconciled: CI selects both memory and retirement runtime contracts; public deployment preserves staged memory credential provisioning without the removed transport configuration input. Routed documentation retains both contracts.
- Migration: no-op revision `fa6ffd5fe1f2` joins staging and retirement histories without changing schema or data.
- Verified: API/UI static checks, a single Alembic head, chart lint/render, memory isolation, monitoring, 104 focused API tests, and all 652 browser tests pass. Both rebuilt runtime images pass their startup/native/retirement/metrics contracts and all six pinned-image runtime tests.
- Full API run: 3,817 passed and one memory purge contract returned `401` after the cold backend download exceeded the login token lifetime. The unchanged contract passed on a cached-image rerun (25 seconds). The separate Kubernetes mutation test remains excluded under the read-only infrastructure restriction.

### 2026-10-07 — Verify review follow-up slices — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Verified: all 3,335 API tests and 460 browser tests pass after the three review slices. API lint/format/type checks, a single Alembic head, OpenClaw startup and native scheduler/observer contracts, and both runtimes’ fresh/upgraded/restored retirement checks pass.
- Preserved: the separate Kubernetes mutation test remains excluded under the read-only infrastructure restriction. Runtime message checks use native dry runs; no live provider messages or deployment changes were performed.

### 2026-10-07 — Clarify native setup and compatibility — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Corrected: Telegram group setup explains administrator access or disabling privacy and re-adding the bot; runtime mention/reply and Connection gates still apply.
- Documented: read-only rollout preflight checks live API, Communications, and worker process allowlists before the pre-upgrade migration hook.
- Compatibility: reconnect stays in the v1 operation inventory, marked deprecated with terminal `409` and Agent restart guidance. Authentication and tenant/permission handling remain intact.
- Verified: all 70 Connection integration tests, both public API contract tests, API static checks, and the single migration head pass.

### 2026-10-07 — Protect retained rollout columns — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Corrected: Alembic autogeneration cannot propose dropping the three unmapped legacy Connection columns before deployed-consumer cutoff. Explicit contraction remains a later migration.
- Verified: real PostgreSQL metadata comparison reproduces the unguarded drop proposals, preserves those columns with the guard, and still detects unrelated additions, removals, and type changes. API static checks and the single migration head pass.

### 2026-10-07 — Harden startup retirement audit — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Corrected: malformed jobs cannot abort startup or hide later repair warnings; managed files and symlinks are removed safely. Genuine required plugin-removal failures remain fatal.
- Corrected: inactive jobs and OpenClaw main-session jobs without delivery are excluded. OpenClaw audits effective merged native defaults, avoiding both healthy-home warnings and stale saved-home acceptance. Jobs and historical spool remain untouched.
- Verified: startup regression tests and fresh/upgraded/restored retirement checks in both pinned runtimes pass, including the actual OpenClaw cron delivery resolver.

### 2026-10-06 — Restore OpenClaw native message-tool access — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Corrected: bridge retirement no longer denies OpenClaw's native `message` tool. Explicit native sends and replies to an Agent's own messages can use the runtime transport; the retired gateway message endpoint remains `410`.
- Upgrade/restore: startup removes only the saved `message` deny entry, retaining unrelated tool restrictions and native message policy. The [runtime contract](../../architecture/runtime-and-deployment.md#runtime-neutral-communications) distinguishes native outbound controls from Connection admission allowlists.
- Coverage: pinned-image regressions exercise actual tool availability, native dry-run sends to an existing message and another channel, and native context guards with fresh/upgraded/restored state. The regression fails before the fix; changing only the builder still fails on upgraded state. CI selects the OpenClaw runtime checks when the message-tool fixture changes.
- Validation: all 447 focused API tests, API lint/format/type checks, OpenClaw startup and native-runtime contracts, and the shared Hermes retirement contract pass.
- Rollout: deploy the API correction and restart affected OpenClaw Agents. No base-image or schema change is required.

### 2026-10-06 — Merge supported-API staging compatibility — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Preserved: staging `f07f4c05` Personal API Key, discovery, and permission contracts alongside the retired gateway boundary. The API documentation conflict retains both contracts; the merge leaves runtime source unchanged.
- Migration: revision `a309cd8a0ccc` merges the gateway-retirement and staging API-key histories without schema or data changes.
- Verified after merge: all 3,314 API tests and 460 browser tests pass, along with API/UI static checks, a single Alembic head, CI YAML parsing, and selection of the OpenClaw workflow for message-tool fixture changes. The separate Kubernetes mutation test remains excluded under the read-only infrastructure restriction.

### 2026-10-04 — local Web Chat reload recovery

- Fixed: the local Communications server has a five-second graceful shutdown
  bound in Compose and both Make entrypoints, so active runtime control streams
  cannot block code reloads indefinitely. Pending messages remain durable and
  runtimes reconnect after reload. No protocol or production deployment change.
- Verified: the real Uvicorn reload regression fails without the timeout and
  passes for both Compose and native launch commands with an open control stream.
  API lint, formatting, types, and Make command parsing pass. The running local
  gateway has been recreated with the new timeout.

### 2026-10-03 — Merge staging compatibility — [PR #263](https://github.com/aai-labs/agent-barn/pull/263)

- Preserved: staging spend-limit configuration and terminal-error tracking alongside bridge-free Web Chat/Email runtime delivery; the retired initiated-send execution binding remains removed.
- Reconciled: staging Scheduled runs and native file-attachment prompt policies remain, with native origin/home-target guidance retained. Runtime tool and transport boundaries stay code-owned.
- Migration: revision `2519037fd3ea` merges the gateway-retirement/driver-default and self-service spend-limit branches without rewriting either history. Historical migration fixtures use reflected Organization/Agent tables instead of projecting new spend-limit columns into older schemas.
- Verified after merge: 3,294 API tests, 452 browser tests, 15 focused migration tests, and 69 focused policy/adapter/spend-notice tests pass. API/UI static checks, one migration head, Helm lint/render, and deployment YAML checks pass. Both merged images were rebuilt locally; Hermes image contracts and Skill discovery, plus OpenClaw smoke/native/startup contracts, pass. The separate Kubernetes mutation test remains excluded under the read-only infrastructure restriction.

### 2026-10-03 — Review verification: complete Docker-backed checks — PR pending

- Verified: `make test-api` passes all 3,155 tests; `make test-ui` passes all 434 browser tests. API lint/format/types, UI lint/types, one migration head, and Helm lint/render pass.
- Runtime evidence: Hermes smoke/PVC/native-access/observer/scheduler/retirement contracts pass against `native-gateway-hermes:slice2`; OpenClaw smoke/native-scheduler/observer/retirement/startup contracts pass against `openclaw-base:0.7.2`. Hermes pinned-image Skill discovery also passes. Both retirement fixtures cover fresh/upgraded/restored state using current generated configuration and mounted scripts.
- Regression evidence: the new PostgreSQL Email-health test fails against the pre-fix `record_health` method and passes unchanged against the fix. The retirement permission test also has recorded red/green evidence.
- Limit: the separate Kubernetes client mutation test is excluded from `make test-api` and remains unrun under the read-only infrastructure restriction. Deployment cutoff verification remains separate from these local tests.

### 2026-10-03 — Re-review follow-up: preserve independent retirement warnings — PR pending

- Corrected: failed advisory-report writes retain the job-store audit result and report a separate `report_write=failed` warning. Permission regressions cover both absent and unreadable stores and skip under root, which bypasses directory permissions.

### 2026-10-03 — Review follow-up: remove unreachable reconnect UI — PR pending

- Removed: unreachable reconnect mutation, confirmation, response DTO/schema, and recovery-action literal. The compatibility route retains authorization and tenant scoping but documents its terminal `409` instead of a successful `202`. Historical reconnect counts and journal identities remain readable.
- Corrected: Discord browser fixtures use native ownership and no gateway recovery; the historical diagnostics test verifies Agent restart guidance instead of simulating successful reconnect. Four focused browser checks, UI lint/type checks, and API static checks pass.

### 2026-10-03 — Review follow-up: remove redundant delivery exclusions — PR pending

- Removed: native allowlist parameters and redundant exclusions from gateway Delivery claims, plus the unused general enabled-Connection scan. Claims retain the fixed Web Chat/Email inclusion filter.
- Coverage: existing inbound/outbound claim integration tests continue proving native rows cannot be claimed; only the unused scan test is removed.

### 2026-10-03 — Review follow-up: avoid unchanged Email health writes — PR pending

- Corrected: revision-guarded Email configuration checks skip updates when status and safe error fields are unchanged, preserving `last_health_at` and avoiding row churn. Native observer health continues refreshing heartbeat timestamps.
- Synchronized: runtime observer audit identity replaces the retired supervisor name; the RBAC brief lists the bounded background Email scan.
- Verified: PostgreSQL regression coverage checks repeat maintenance cycles preserve the row version and timestamp. With Docker available, the regression fails at the timestamp assertion using the pre-fix method and passes using the current method.

### 2026-10-03 — Review follow-up: tolerate an unwritable retirement report — PR pending

- Corrected: failure to save the advisory retirement report logs `report_write=failed` without masking unreadable native stores instead of blocking Agent startup. Managed plugin removal still fails loudly; job stores and history remain untouched.
- Verified: a real read-only state-directory regression fails with the old script and passes with the fix.

### 2026-10-03 — Review follow-up: fence old replicas during cleanup rollout — PR pending

- Corrected: the chart retains the hard-coded native allowlist Secret key while current code ignores it, preventing older replicas from restoring gateway fallback when restarted during the pre-upgrade hook.
- Follow-up: remove the key only after every application replica and background worker uses fixed ownership. Config, chart value, Helmfile, and workflow inputs remain removed.

### 2026-10-02 — Native gateway cleanup: retire unused capability declarations — PR pending

- Removed: unadvertised initiated-delivery, processing-feedback, and supervised-ingress capability enum members and the unreachable provider-session reconnect mutation path. The existing reconnect endpoint retains its permission/scoping checks and terminal conflict response; historical reconnect journal/event identities and the exported metric remain supported. Gateway-owned Web Chat/Email still report Delivery retry; native Connections report no gateway recovery actions.
- Corrected: Hermes health sidecar documentation now separates process liveness from native provider-session health.
- Verified: the full API baseline (3,153 tests), 148 focused post-edit plugin, Connection, Delivery, and metrics tests; API static checks and a single migration head; both built-runtime native/legacy-state contracts; UI lint/type checks and focused native recovery browser tests. Physical columns and compatibility routes retain their documented deployed-consumer cutoffs.

### 2026-10-02 — Native gateway cleanup: synchronize ownership documentation (slice 5c) — PR pending

- Updated: the native gateway ADR is accepted with permanent code-owned Platform transport; the earlier gateway ADR is partially superseded. Existing decision rationale and historical change entries remain intact.
- Synchronized: local setup, system map, Agent configuration/restart guidance, shared-protocol progress, reporting coverage, and approval cleanup status with the implemented native/Web Chat/Email boundaries.
- Follow-up: physical legacy columns and compatibility routes remain until the [rollout runbook](../../guidelines/operations.md#native-runtime-gateway-rollout) cutoffs are demonstrated. Documentation synchronization establishes no deployed-consumer cutoff or live native-provider smoke evidence.

### 2026-10-02 — Native gateway cleanup: retire provider-session error adapter (slice 5b) — PR pending

- Removed: the retired WebSocket-session exception adapter and direct API `websockets` requirement. Web Chat/Email HTTP, network, runtime failure normalization and safe diagnostics remain; historical provider close-code details still render through their stored structured metadata.
- Dependency boundary: FastAPI standard/Uvicorn still includes `websockets` transitively; supported server extras and native runtime packages remain intact. Regenerate the lockfile without unrelated dependency upgrades.
- Follow-up: audit remaining documentation; physical schema contraction and compatibility routes still require deployed-consumer cutoff evidence.

### 2026-10-02 — Native gateway cleanup: remove deployment allowlist wiring (slice 5a) — PR pending

- Removed: the ignored Config input and compatibility projection, API chart value/Secret key, Helmfile forwarding, both deployment workflow inputs, and the deployment-spec entry. Native/gateway ownership stays code-owned; stale external environment entries do not affect startup or ownership. Test setup now uses fixed ownership without an allowlist.
- Verified: chart lint and rendering tolerate stale legacy chart overrides without emitting the retired Secret key; a synthetic Helmfile build and workflow YAML checks retain their deployment structure. No deployment or externally managed variables were changed.
- Rollout: all application replicas must already use fixed ownership before upgrading to the chart that removes the shared Secret key; an older flag-controlled replica could restart during the pre-rollout Secret hook. The [runbook](../../guidelines/operations.md#native-runtime-gateway-rollout) requires an intermediate fixed-ownership application rollout with the older chart.
- Follow-up: `websockets` still has a caller in shared failure classification, so it remains for a separate review. Physical schema contraction and compatibility routes still require deployed-consumer cutoff evidence.

### 2026-10-02 — Native gateway cleanup: remove retired Connection mappings (slice 4c) — PR pending

- Removed: current driver-key and ingress-lease mappings, stale update exclusions, and legacy-field writes during Connection retirement and Agent deletion. New writers omit these columns and require the already-prepared driver database default.
- Compatibility: physical columns and their historical values remain for older readers/writers. These values are inert and untouched by current code; provider credentials and fingerprint/scope identities still scrub on retirement/deletion. Prior migration tests use reflected historical schemas so they continue proving preservation independently of current mappings.
- Preserved: Connection CRUD and native policy, Web Chat/Email deliveries and durable claim leases, historical transcripts/journals, and native home targets. Physical column removal and default downgrade retain their [deployment ordering requirements](../../guidelines/operations.md#native-runtime-gateway-rollout).
- Follow-up: ignored deployment-configuration and dependency cleanup; physical schema contraction and compatibility-route removal require deployed-consumer cutoff evidence.

### 2026-10-02 — Native gateway cleanup: stop driver credential minting (slice 4b) — PR pending

- Changed: Connection creation and lazy Web Chat creation stop minting retired gateway driver credentials. The application and database default the retained non-null driver column to an empty string, preparing future writers to omit it without breaking older mapped readers/writers.
- Preserved: existing driver values, encrypted provider credentials, native Connection policy, historical data and ingress-lease columns. Connection retirement and Agent deletion still scrub credentials and clear legacy leases. Downgrade removes the database default without modifying rows; see the [writer ordering requirement](../../guidelines/operations.md#native-runtime-gateway-rollout).
- Follow-up: remove driver/ingress-lease mappings and remaining consumers in the next code slice; defer physical column removal until deployed mapped readers/writers exit. Durable Web Chat/Email claim leases and native home targets remain supported.

### 2026-10-01 — Native gateway cleanup: retire stranded native work (slice 4a) — PR pending

- Delivered: an idempotent data-only migration cancels pending/processing native chat gateway Deliveries, clears claims/leases/awaiting-input, and records one content-free retirement journal per changed row. It preserves Web Chat/Email work, all terminal history, Connections/credentials, transcripts and prior journals.
- Compatibility: cancellation uses existing `CANCELLED` and `policy_rejected` values; no columns or enum values are added/dropped. The journal records transport-policy rejection, not successful handling. Downgrade leaves cancellations/history in place and never replays work. The [rollout runbook](../../guidelines/operations.md#native-runtime-gateway-rollout) requires older applications to fence native transport before this migration.
- Changed: live queue diagnostics and queue gauges exclude native Platforms before migration; historical pending/cancelled counts remain visible. The fixed retirement reason is allowed through diagnostic redaction. Existing cancellation exclusion from handled-rate/response-time metrics remains.
- Follow-up: driver-credential defaults/minting and ingress-lease mapped-field preparation, followed by physical schema contraction only after old application readers/writers exit. Native home targets and useful historical initiated identity stay intact.

### 2026-10-01 — Native gateway cleanup: narrow durable delivery interfaces (slice 3f) — PR pending

- Removed: no-op provider feedback lifecycle hooks/contexts/stages, terminal-feedback orchestration, feedback-only status queries, and the outbound processor's gateway-service dependency.
- Changed: `GatewayDeliveryPlugin` owns Web Chat/Email reply sending, runtime prompt framing, and progress policy. Registry resolution requires both gateway ownership and that interface; native definitions retain configuration/setup, home-target and Teams relay behavior without gateway sending methods. Historical initiated outbound origins are rejected before provider send; envelope/schema history remains.
- Preserved: durable runtime claim/reply/completion, renewal, cancellation, approvals, safe error/status wakeups, native ownership fences, and reply idempotency/recipient binding. Provider failures continue through durable normalized retry/terminal state rather than a feedback callback.
- Follow-up: stranded queue/lease data and schema cleanup, with rollout evidence required before removing the authenticated initiated-message `410` or Email compatibility URL. Shared websockets error classification still has a surviving caller, so dependency removal is deferred.

### 2026-10-01 — Native gateway cleanup: remove retired ingress interfaces (slice 3e) — PR pending

- Removed: the gateway driver event route and per-Connection provider webhook, their service entrypoints, provider-session/admission-context/enrichment hooks, and the unused durable thread-ownership lookup. Retired gateway ingress returns `404` without creating work.
- Preserved: the authenticated Teams public API relay, JWT and canonical admission, and all Web Chat/Email runtime delivery behavior. Email normalizes policy directly and its address resolves only to an enabled active Email Connection.
- Compatibility: the mailbox-addressed Email route remains in Communications with the same authentication, payload and idempotency as the product API. Remove it after deployed Worker destinations are confirmed to use API ingress; repository routing alone does not establish that cutoff. The authenticated initiated-message `410` handler also retains its existing rollout cutoff.
- Follow-up: remove no-op feedback and narrow the durable delivery interface, then proceed to stranded-state/schema cleanup.

### 2026-10-01 — Native gateway cleanup: bounded Communications maintenance (slice 3d) — PR pending

- Removed: provider ingress supervisor, per-Connection parked tasks, retry/session loops, and ingress lease claim/release operations. Historical lease columns remain for the separate schema cleanup.
- Delivered: bounded Email configuration-health scans, revision-guarded serialized health writes, and retrying journal retention batches across all Platforms. Web Chat and native Connections receive no configuration-health writes. Email readiness checks include the environment configuration gate and never run a provider session or send mail.
- Preserved: Web Chat/Email durable deliveries, runtime claim leases, reply/approval/cancellation behavior, native observer health and historical journals. Details and batch limits belong to the [runtime contract](../../architecture/runtime-and-deployment.md#connection-failure-recovery).
- Follow-up: narrow shared Platform interfaces and compatibility ingress; remove stranded queue/lease schema only in the data-cleanup slice.

### 2026-10-01 — Native gateway cleanup: remove Slack/Teams transports (slice 3c) — PR pending

- Removed: Slack Socket Mode, gateway normalization/admission/enrichment, senders, reactions/status feedback, and approval rendering/value handling; Teams gateway senders and enrichment; unused provider client methods and failure-notice helpers. Native chat catalogue entries no longer advertise retired gateway transport/send/component capabilities.
- Preserved: Slack policy-checked native home-target resolution and provider validation/directories; Teams token validation, Bot Framework JWT verification, app packages, canonical public-relay message/invoke admission and raw response passthrough. Native runtime configuration and observers, Web Chat/Email replies, and shared `APPROVAL_METADATA_KEY` remain.
- Changed: native scheduled home-target settings use the internal `NativeHomeDeliverySettings` mixin; the stored `default_delivery_target` schema and recipient policy remain the same and do not authorize initiated sends.
- Follow-up: replace ingress lease maintenance and narrow shared gateway interfaces/compatibility ingress. Websockets remains referenced by shared error classification until that cleanup; remove dependencies only after their surviving callers are gone. Historical delivery formats and schema contraction remain separate.

### 2026-10-01 — Native gateway cleanup: remove Discord/Telegram transports (slice 3b) — PR pending

- Removed: Discord Gateway sessions, interaction acknowledgements, senders and approval components; Telegram polling and senders; both providers' gateway normalization/enrichment and processing feedback, with their retired capability declarations. Provider clients no longer expose message-send or transport-only lookup methods.
- Preserved: settings, credential validation/fingerprinting, setup hints, Discord directories and install links, native runtime configuration, observers and health, and shared approval metadata/value handling used by Web Chat and the remaining Slack transport. Telegram setup guidance now describes native mention/reply admission consistently.
- Verified: native-only boundary tests fail against the old send implementations and pass after removal; retained validation and credential-scoped directory tests pass.
- Follow-up: remove Slack/Teams transport while retaining Slack home-target resolution and Teams public authentication/admission/relay, then replace ingress lease maintenance. Keep the legacy message handler until its documented rollout cutoff.

### 2026-10-01 — Native gateway cleanup: remove initiated-message backend (slice 3a) — PR pending

- Removed: the initiated-message service/repository, destination and context DTOs, execution-token signing/verification/issuance, and their unused Connection queries. Runtime claims keep delivery/attempt identity; Web Chat/Email replies and approvals retain their existing protocol.
- Changed: the legacy message path is a small authenticated `410` handler, absent from OpenAPI and independent of the retired request body. It creates no delivery, transcript, or journal entry. Its removal requires the [deployed-client cutoff](../../guidelines/operations.md#native-runtime-gateway-rollout).
- Follow-up: remove fenced chat provider sessions/senders and replace lease-based maintenance in the next slices. Keep historical envelope formats, submission columns, and restore compatibility for the later data-retirement work.

### 2026-10-01 — Native gateway cleanup: retire the runtime messaging bridge — PR pending

- Removed: both runtime messaging plugins, the message CLI wrapper, scheduled capture/spool drain, execution binding, and the Hermes completion-capture image patch. The shared Web Chat/Email adapter and Hermes history patch remain.
- Changed: each boot removes managed retired-plugin artifacts and prevents persisted config from re-enabling them. Content-free job audit reports gateway-era destinations needing repair; it preserves schedules and history, leaves old spools unread, and never guesses a recipient. Runtime policy uses native replies and scheduled delivery; separate initiated sends remain unsupported, and OpenClaw denies its broader `message` tool.
- Follow-up: remove the fenced provider transport implementations and the `410` compatibility message API/service in the next slice. Older running pods still need restart; see [rollout guidance](../../guidelines/operations.md#native-runtime-gateway-rollout).

### 2026-10-01 — Native gateway cleanup: permanent transport ownership — PR pending

- Delivered: Slack, Discord, Telegram, and Teams always use native transport on Hermes and OpenClaw. Claims, expired-lease recovery, supervision, recovery reads, runtime configuration, and Agent Webhook eligibility follow one fixed Platform declaration, independent of deployment allowlists.
- Changed: native gateway ingress/replies and stale runtime completion/renewal are fenced; authenticated legacy initiated sends return terminal `410` without queuing. Teams' public route always authenticates, applies policy, and relays to the runtime with response passthrough. Platform catalogue metadata drives the dashboard's apply-and-restart flow, with compatibility for older API metadata.
- Follow-up: remove the runtime bridge in the next reviewed slice. Old PVC/job routing and restore sanitation still require their own evidence; no schema contraction or stranded-state replay is included here. See the [ownership contract](../../architecture/runtime-and-deployment.md#platform-plugin-boundary) and [rollout guidance](../../guidelines/operations.md#native-runtime-gateway-rollout).

### 2026-10-01 — Native gateway cleanup: recovery controls — PR pending

- Delivered: native Connections reject gateway reconnect and historical Delivery retry without changing their health or durable history. Gateway Connections without a supervised provider session reject reconnect; gateway Delivery retry remains available. Recovery retains the existing Agent update authorization and tenant concealment behavior.
- Changed: Connection responses add effective transport and supported recovery actions. Dashboard diagnostics use those actions to gate controls, show native Agent restart guidance, and retain readable history. Older API responses remain accepted with recovery controls hidden. The [runtime recovery contract](../../architecture/runtime-and-deployment.md#connection-failure-recovery) owns these behaviors.
- Follow-up: fix chat-platform ownership by Platform and remove the deployment switch and gateway fallback in subsequent reviewed slices; obsolete runtime plugin removal has not landed yet.
### 2026-10-02 — Drop the gateway messaging policy from AGENTS.md — PR pending

- Changed: The "Message Delivery" section appended to every Agent's AGENTS.md (from [PR #188](https://github.com/aai-labs/agent-barn/pull/188)) is removed. It told Agents to send through the deprecated `agentbarn-message` client and never to call the message tool from a cron run. Since OpenClaw Slack and Discord run in OpenClaw's own gateway, native Agents read it as binding and refused sends their gateway supports: a Pipedrive Sales Analyst Agent refused to post its scheduled daily update as a header message with the update in its thread. A "Scheduled runs" section keeps the runtime-neutral rule that an empty scheduled run returns a silence marker.

### 2026-09-30 — Use Agent identity in the Slack manifest — PR pending

- Changed: the copied Slack manifest uses the active Agent configuration's description for `display_information.description` and the Agent's name for `display_information.name`, bounded to Slack's 140- and 35-character limits. The bot-user display name is a lowercase `a-z0-9._-` form of the Agent name, capped at 80 characters; names with no ASCII form fall back to `agent-` plus the name's hex code points. Names and descriptions are trimmed.

### 2026-09-22 — Retire the webhook Platform — PR pending

- Removed: the unreleased webhook Platform Plugin and everything it alone required — minted connection credentials with one-time reveal and rotation, the several-Connections-per-Agent `singleton_key` index, the calls endpoint and its UI, Delivery Kind with `session_key`, the execution policy module, the delivery release route, `WebhookRequestRejected`, EVENT conversations, and their tests. External HTTP triggers are now [Agent Webhooks](../agent-webhooks.md), which never create a Communication Delivery.
- Changed: the runtime Communications protocol is version 2 again. Version 3 is still accepted on the wire because staging pods speak it; their adapter falls back to version 2 behaviour, so they keep working until their Agent restarts.
- Changed: migration `b6d4f0a91c37` deletes webhook Connections with their deliveries, journal entries, and transcript rows, then drops the columns only that Platform used and restores the one-Connection-per-Platform index. The `EVENT` value stays on the `conversationtype` enum because PostgreSQL cannot drop one; nothing writes it.
- Kept: the `WebhookRequest` and `verify_webhook` plugin seam and the hardened provider webhook route, which Microsoft Teams ingress uses.

### 2026-09-17 — Move Microsoft Teams to the runtime-owned transport — PR pending

- Fixed: Teams app packages declare `supportsFiles: true`, enabling supported file intake in one-to-one bot chats. Teams' bot file API does not support channel or group-chat uploads; those require a separate Microsoft Graph OAuth integration.
- Changed: enabled Teams Connections use the runtime-owned Bot Framework adapter on Hermes and OpenClaw when `teams` is in `COMMUNICATIONS_NATIVE_PLATFORMS`. The Azure messaging endpoint remains the public Agent Barn Connection webhook, but its ingress now terminates at the product API. A focused API relay verifies the JWT, enforces the existing DM/channel policy, and relays accepted raw activities and their Authorization header to the Agent's private port 3978 listener; runtime webhook ingress no longer depends on the Communications deployment. Gateway-owned Teams remains an API-proxied rollback path when `teams` is not enabled.
- Changed: the relay passes the runtime's status, body, and content type back to Bot Framework so Adaptive Card `invoke` responses and other native lifecycle behavior remain intact. Policy denials are acknowledged without reaching the runtime; stopped or unreachable Agents return 503 for provider retry. The relay itself never retries a POST, avoiding duplicate activity processing.
- Changed: Hermes receives its documented `TEAMS_*` environment contract. OpenClaw installs `@openclaw/msteams` at the pinned core version and receives credentials only through its documented `MSTEAMS_*` environment variables; no Teams secret is persisted in `openclaw.json`. Both runtime observers translate OpenClaw's internal `msteams` key back to the product key `teams`.
- Delivered: Teams gains an optional Home conversation for originless runtime-owned scheduled results. Agent Services expose port 3978 only when they own an enabled runtime-owned Teams Connection and remain private ClusterIP Services.
- Operations: deploy the shared native-platform flag, then restart every running Teams Agent so its listener and Service port exist. OpenClaw base image 0.7.1 aligns the preinstalled Teams plugin contract with core 2026.8.2.

### 2026-09-17 — Mirror native runtime transcripts into dashboard history — PR pending

- Fixed: native Slack and Discord conversations are now visible in the dashboard. The native runtime observer sends normalized inbound and outbound transcript messages alongside its existing content-free Connection Journal telemetry; Agent Barn authenticates the Agent, resolves its active Connection, and idempotently upserts the existing conversation-history rows. Journal entries remain content-free and native messages remain outside the claimable Communications Delivery workflow.
- Fixed: the Hermes observer mirrors every observed outbound obligation state. A provider send that reaches `delivered` before the next two-second observer poll is therefore retained in dashboard history instead of being lost for missing its transient `attempting` state.

### 2026-09-17 — Suppress native home-channel onboarding when intentionally unset — PR pending

- Changed: Native Hermes Slack/Discord and OpenClaw Slack/Discord Connections without a configured default delivery target now receive an impossible home-channel sentinel. The runtimes therefore do not send their first-message home-channel setup notice. Explicitly configured home channels remain unchanged; an originless native cron delivery without one fails rather than being sent to an unintended real channel.

### 2026-09-17 — Move Telegram to the native gateway — PR pending

- Changed: enabled Telegram Connections run in the runtime's native Telegram adapter on Hermes and OpenClaw when `telegram` is in `COMMUNICATIONS_NATIVE_PLATFORMS`, using the existing supervisor, expired-lease recovery, and claim cutoff. The runtime owns polling, sessions, replies, approvals, progress, and scheduled delivery to origin. Running Agents lose gateway ingress on deploy and must be restarted. Telegram allows one poller per bot token, so the API flag should roll out before those restarts.
- Changed: native group messages require a mention of the bot or a reply to it; DMs never do. Allowed groups, Group access, Direct messages, and Allowed DM senders keep their meaning. On Hermes an Allowed DM sender is also admitted in any group the Connection allows, which admits every member anyway.
- Delivered: Telegram Connections gain an optional Home chat. Native Hermes receives it as `TELEGRAM_HOME_CHANNEL` and OpenClaw as `channels.telegram.defaultTo`, so scheduled results without an originating chat are delivered there. Without one, both runtimes receive the same no-home sentinel as Slack and Discord, which suppresses their home-channel setup notice.
- Changed: Telegram setup no longer asks native Connections to disable privacy mode, since mentions and replies already reach the bot.
- Changed: OpenClaw uses the Telegram channel bundled in its core, so `start.sh` installs nothing for it and `healthz-server.js` reports Telegram health after its first successful poll.
- Delivered: `hermes-base/test-image.sh` drives each policy combination through the pinned Hermes Telegram adapter and gateway authorization chain.
- Removed: Agent Barn's terminal failure notice for native Telegram; the runtime reports its own failures.

### 2026-09-17 — Move OpenClaw Slack and Discord to the native gateway — PR pending

- Changed: enabled Slack and Discord Connections on OpenClaw Agents run in OpenClaw's native channel plugins when their Platform is in `COMMUNICATIONS_NATIVE_PLATFORMS`. The native cutoff (supervisor, expired-lease recovery, inbound and outbound claims) no longer checks the Agent's runtime. OpenClaw Agents already running with a native Platform lose gateway ingress on deploy and must be restarted onto base image 0.7.0.
- Changed: `openclaw-base` 0.7.0 moves core to 2026.8.2 (2026.6.11 had a reply-session init race that dropped Discord file uploads). OpenClaw Agents install `@openclaw/slack`, `@openclaw/discord`, and the Firecrawl plugin from npm at the core's version on first start, because 2026.8 only trusts recorded npm installs with plugin state.
- Changed: Agent start projects each native Connection into `channels.slack`/`channels.discord`. Tokens go into the Secret, and `AGENTBARN_SCHEDULED_DELIVERY=0` hands cron delivery to OpenClaw. Discord replies open a thread per message, as on Hermes, but OpenClaw does not require a mention inside threads it created. Slack's DM allowlist applies only to DMs here, while Hermes applies it to channel senders too.
- Delivered: the `agentbarn-observer` OpenClaw plugin reports `provider_observed`, `agent_claimed`, `model_completed`, and delivery stages. `healthz-server.js` reports connection health transitions from the gateway health snapshot. Both are content-free, and base-image CI drives the observer through the pinned hook runner.

### 2026-09-16 — Move Hermes Discord to its native gateway — PR pending

- Changed: enabled Discord Connections on Hermes can run in Hermes' native Discord adapter alongside native Slack. Agent Barn projects the bot token, mention policy, home channel, and Verbose mode at Agent start; Hermes owns sessions, replies, approvals, progress, reconnects, and scheduled delivery.
- Changed: Discord adopts Hermes' native global user, role, and channel gates plus Allow all users. Agent Barn projects those settings directly into Hermes; the runtime observer is telemetry-only and reports content-free `provider_observed` Journal stages.
- Fixed: Discord directory discovery identifies its bot-token REST calls with a User-Agent, allowing the Connection editor's Browse server selector to load the bot's servers instead of silently appearing empty.
- Changed: native Discord is excluded by the same generic supervisor, stale-recovery, inbound-claim, and outbound-claim cutoff used by native Slack. Gateway-owned Discord remains unchanged when Discord is not in `COMMUNICATIONS_NATIVE_PLATFORMS` or the Agent is not Hermes.

### 2026-09-16 — Close Hermes native Slack ownership seams — PR pending

- Changed: Agent Barn's supervisor, expired-lease recovery, and inbound/outbound Delivery claim paths all exclude native Hermes Platforms. This prevents stale Slack work from reaching either the shared runtime adapter or provider sender after the Connection has moved to Hermes.
- Changed: Native Hermes disables the Agent Barn scheduled-completion capture and does not start its persisted spool drain; Hermes owns cron delivery for the whole runtime. Gateway-owned Connections on the same Agent can still use the runtime adapter for ordinary inbound delivery.
- Changed: The Connection chooser omits Platforms that already have an active Connection. Delivery Journal rows show their historical stage without repeating the Delivery's live current status on every row; the current status remains visible once at the end of the Delivery timeline.

### 2026-09-16 — Provider-credit failure feedback across messaging channels — PR pending

- Delivered: A terminal runtime failure now uses the same safe, normalized reason in Discord, Slack, Telegram, Teams, and Web Chat. Telegram replies to the originating message, Teams reuses the inbound activity's stored conversation routing, and Web Chat exposes the existing delivery error summary to the dashboard. Non-retryable provider failures, including HTTP 402 credit or billing failures, become terminal immediately instead of consuming the remaining runtime attempts.
- Changed: Processing feedback carries provider-owned routing metadata only inside the Platform Plugin boundary. No migration is required; Web Chat reads the existing `CommunicationDelivery.last_error_message` field.

### 2026-09-16 — Discord approval prompts fit the message limit — PR pending

- Changed: a Discord command-approval prompt is rendered by the plugin instead of being sent as the runtime's text, so the command is bounded and the message stays inside Discord's 2,000-character `content` limit; a long command previously failed the send with 400 and dead-lettered the reply.
- Changed: Discord ingress now forwards component interactions as well as messages, acknowledging each over HTTP before the gateway persists it, since the interaction token expires after three seconds. Message handling, intents, and every other platform's ingress are untouched.

### 2026-09-14 — Remove the obsolete Slack announce-steps setting — PR pending

- Removed: Slack Connections no longer expose the unused **Announce steps** setting. The schema-driven Connection form drops the checkbox with the backend schema; the Agent-level **Verbose mode** setting remains the single control for runtime progress messages.
- Changed: Slack's Connection schema advances to version 2. Existing `verbose_mode` values are removed from persisted Slack Connection settings, and validation temporarily discards that one legacy key so Connections written by an older replica remain usable during a rolling deployment. Other unknown settings remain rejected.

### 2026-09-14 — Markdown replies on Slack — PR pending

- Changed: Slack replies are sent as a `markdown` block, so the standard Markdown Agents write (bold, links, headings, lists, code blocks, tables) renders instead of showing raw `**` and `[label](url)`. The plain `text` is still sent as the notification fallback. A reply carrying Slack mention markup (`<@…>`, `<#…>`, `<!…>`), which the markdown block does not document, or longer than the block's 12,000-character cap keeps the previous mrkdwn text path. Approval prompts keep their existing section and button blocks.

### 2026-09-11 — Manual approval mode always asks — PR pending

- Fixed: A Hermes Agent in manual mode could stop prompting entirely. An `always` answer on a dangerous-pattern finding is stored as the pattern, approving the whole category, and the pinned runtime consults that allowlist before it branches on the approval mode. Once `always` began surviving restarts, a grant made while the Agent ran in auto mode silenced manual mode after the switch.
- Changed: Permanent grants are kept in an Agent Barn-owned file beside the runtime config and handed to Hermes only outside manual mode, so they return when the Agent leaves manual mode rather than being discarded. In manual mode the approval prompt offers only `once` and `deny`, and in every mode the adapter accepts only an answer that was offered, so a typed `always` cannot create the grant the buttons withheld.

### 2026-09-11 — Readable command approvals and the approval envelope field — PR pending

- Changed: A Hermes approval prompt now renders the command as a fenced block bounded at 2,500 characters, counting any dropped remainder explicitly rather than truncating silently, and neutralises a fence inside the command so it cannot terminate the block early. The idempotency suffix is keyed on the run and command rather than the SSE frame counter, which restarted on a re-drain and could either duplicate a prompt or drop it against an existing delivery's envelope.
- Changed: Answering `always` is now permanent. Hermes persists that grant as root-level `command_allowlist` in `/opt/data/config.yaml`, which the Hermes start script previously overwrote from the ConfigMap on every boot; it now merges, reasserting every settings-derived key while carrying only the allowlist forward. The generated config also pins `approvals.timeout`, `approvals.cron_mode`, and `approvals.single_query_mode` to the pinned image's own defaults so a runtime upgrade cannot move the policy silently, and the image smoke test asserts those keys, the allowlist key, and the `approval.request` event shape still exist.
- Delivered: `RuntimeReplyCreate` and `OutboundCommunicationEnvelope` accept an optional `approval` payload carrying the approval's identity, command, and the runtime's own offered choices, plus an `interactive_components` Platform Capability. The field is omitted from a stored envelope entirely when absent, so an ordinary reply serialises exactly as it did before and stays readable by a replica that predates the field. Only an approval prompt carries it. Outbound envelopes are persisted and re-validated on every retry under `extra="forbid"`, so the release that can read the field must be fully rolled out before any release writes it; otherwise an older replica rejects the envelope, exhausts its retries, and dead-letters a row that blocks its whole ordering key.
- Changed: The sample Slack manifest enables interactivity. Apps created from an earlier manifest need **Interactivity & Shortcuts** switched on before approval buttons become clickable; Socket Mode requires no request URL and no reinstall, and the typed reply keeps working either way.

### 2026-09-10 — Agent-initiated message delivery — [PR #188](https://github.com/aai-labs/agent-barn/pull/188)

- Delivered: Hermes and OpenClaw can durably submit scheduled final responses to Communications. On Hermes, jobs created in a conversation return to that Connection, channel, and thread, and jobs created at startup use the Agent's single configured default. OpenClaw uses the default only when the completion has no recorded origin; its pinned cron hook exposes a delivery-channel label rather than the creating conversation, so those unmappable completions are refused until origin can be captured at job creation. Shared silence markers suppress empty scheduled updates.
- Delivered: An interactive send requires a live inbound execution token and resolves only through that execution's Communication Connection. Scheduled submissions may use only their recorded origin or configured default; neither flow accepts a model-selected Connection ID.
- Changed: Slack is the only Platform Plugin advertising agent-initiated delivery. It resolves channel and user targets, applies the current Connection allowlists again before provider delivery, and stores the resolved destination so retries cannot change recipients.
- Changed: Initiated submissions persist canonical message and delivery state atomically under an Agent-scoped idempotency key, use a distinct `initiated_queued` journal stage, and retry scheduled completions from a runtime-local SQLite spool that abandons permanent 4xx refusals without retrying, stops after about a day of transient failures, and prunes settled rows after seven days. The Connection editor configures the one default target enforced by PostgreSQL.
- Changed: Hermes executes `BOOT.md` through its local `/v1/runs` API at startup, and both runtime image workflows exercise the messaging hooks whenever shared messaging or runtime startup code changes.
- Verified: API integration tests cover destination/context authorization, idempotency, policy revalidation, tenancy, and default conflicts. Pinned-image contracts cover the Hermes scheduler patch and OpenClaw completion/tool hooks.

### 2026-09-06 — Hermes DM history continuity — PR pending

- Fixed: Consecutive Hermes deliveries now explicitly resume the persisted Connection/location/thread session through `/v1/runs`. Previously the shared session ID selected persistence identity but supplied no prior messages to inference, so the Agent treated each DM as its first turn despite history remaining in SQLite.
- Changed: The Hermes base image adds an opt-in session-history patch preserving native tool messages and compaction lineage. Storage failures fail the turn rather than erasing its context. The adapter and patched image must roll out together; OpenClaw delivery is unchanged.
- Fixed: Hermes renews its active inbound-delivery lease throughout long async runs and approvals. A later message in the same session receives a completed “still working” acknowledgement rather than being silently reclaimed; reclaimed terminal failures now record metrics and provider failure feedback. Verbose progress and approval notices are rate-limited and best-effort, so their transient delivery failures do not fail a live run.
- Fixed: Telegram long-message chunking now measures Telegram's UTF-16 code-unit limit and preserves newline/blank-line content exactly at chunk boundaries.
- Verified: Existing PVC history is reused without a migration.

### 2026-09-04 — Provider gateway close diagnostics — PR pending

- Changed: WebSocket provider close codes are now retained as bounded
  `provider_code` diagnostics while free-form close reasons remain excluded.
  Discord close codes for disallowed or invalid intents (`4014`/`4013`) are
  classified as configuration failures, and authentication close code `4004`
  is classified as an authentication failure, so gateway setup problems no
  longer surface only as opaque `PROVIDER_ERROR` incidents. Their summaries
  include a concrete recovery action—enable Message Content Intent, review the
  intent selection, or replace the bot token—and tell the operator to reconnect.

### 2026-09-03 — Discord bot install link — PR pending

- Delivered: A saved Discord Connection can regenerate its bot install URL on demand. The Connection card's **Get install link** action calls a new `install-link` endpoint, which resolves the bot's application through Discord's `GET /oauth2/applications/@me` using the stored bot token and returns the recommended least-privilege authorize URL — View Channels, Send Messages, Read Message History, and Send Messages in Threads, plus reactions, embeds, attachments, and external emoji. The URL is never persisted, so permission recommendations in code apply to every existing Connection immediately, and the action follows the app-package contract: authorized with `AGENT_UPDATE`, concealed cross-Organization, and rejected with 400 for platforms without the capability.
- Changed: The install link follows the Teams app-package pattern — a new optional `build_install_link` Platform Plugin seam gated by the `INSTALL_LINK` capability, declared and implemented only by Discord. No Connection persistence, validation flow, or read-model shape changed, restoring the simple install workflow the pre-AF-271 wizard offered without its separate Application ID entry. The Discord setup hint now leads with the card action, keeping the OAuth2 URL Generator as the manual alternative.

### 2026-09-01 — Event-driven runtime control and Web Chat cancellation — PR pending

- Delivered: Communications protocol version 2 adds an Agent-initiated SSE control stream. Content-free Redis Streams wake the connected runtime for durable PostgreSQL delivery claims and carry cancellation requests without continuous idle claim polling, a reverse control-plane connection, or an HTTP admin server in every Agent pod. Version-1 delivery routes remain accepted during rolling Agent rebuilds.
- Delivered: Dashboard Web Chat SSE now takes a Redis cursor, replays durable messages, and waits on Agent-scoped stream notifications instead of polling PostgreSQL. Delivery status is included in the Web Chat message read model so waiting state survives remounts and clears durably after cancellation.
- Changed: Web Chat's initial history read is bounded to the newest 500 messages and restores chronological order after the database applies the limit, so older messages cannot permanently hide recent activity.
- Changed: Web Chat SSE now advances with an `id > last_message_id` query for new messages and performs delivery-scoped reads for status signals, keeping the authorized Connection and thread fixed for the stream instead of reauthorizing and rereading the full history on every wakeup.
- Changed: The runtime adapter now applies bounded exponential reconnect backoff after a clean control-stream close as well as an error, preventing a normal EOF from becoming a hot reconnect loop.
- Changed: Runtime cancellation signals received after a Delivery claim but before its in-flight marker are retained in a bounded, expiring handoff so that race cannot silently defer cancellation until the model call completes.
- Changed: The shared runtime adapter now has an explicit Python 3.12 Ruff target and source-grammar regression test, matching the oldest OpenClaw image that executes it while keeping the API package on Python 3.14.
- Changed: The Communications supervisor now admits only Connections declaring supervised or webhook ingress; Web Chat declares neither and no longer acquires a lease or parked task, while a capability-less or unimplemented supervised ingress fails closed as `DEGRADED`.
- Changed: Dashboard SSE connections now obtain bearer headers through the shared API auth interceptor, including proactive refresh and a forced refresh after a 401, instead of reading a potentially stale token directly from the auth store.
- Changed: Web Chat history, thread-list, and stream GETs no longer create the built-in Connection as a side effect. The Web Connection remains lazily provisioned by the first sent message, and a stream that starts before that message adopts the newly created Connection on its next durable wakeup.
- Changed: Web Chat thread mutation path parameters now enforce the same 128-character bound as request/query thread IDs, and the UI URL-encodes the stop-generation thread ID before sending it.
- Changed: Web Chat thread summaries now select and order the newest 100 threads in PostgreSQL before loading fallback-title rows, rather than materializing every user's thread summary in Python.
- Changed: Removed the unused `AGENT_RUNTIME_KIND` Secret entry from both runtime builders; the shared adapter already uses the configured runtime API contract and never read this value.
- Changed: Web Chat stop-generation is explicitly modeled as an idempotent command: the service no longer returns a discarded boolean, and the route continues to return 204 whether it found an active delivery or the turn was already inactive.
- Changed: Redis signal cursor and wait failures now fall back to bounded durable-replay wakeups instead of terminating long-lived runtime or Web Chat consumers; PostgreSQL remains authoritative while Redis recovers.
- Changed: Cancellation is persisted before notification, takes precedence over late successful completion, and atomically prevents reply creation from a cancelled source. The Web Chat read model exposes `cancel_requested_at` while a processing Delivery is still finishing, so the UI stops showing it as awaiting a reply immediately. Both pinned runtimes currently soft-cancel by suppressing the eventual result because neither exposes a proven abort handle for this chat-completions path. Redis remains a wakeup mechanism only—PostgreSQL owns claims, leases, cancellation, idempotency, and reconnect replay—and the runtime adapter uses a bounded five-second safety claim poll for lost wakeups.

### 2026-09-01 — Directory failures are reported instead of crashing — PR pending

- Fixed: A provider-side directory read that failed — a revoked token, a missing scope, a rate limit, an outage — escaped as an unhandled 500, because `SlackFetchError` is not a `ValueError`. Both the preview and saved-Connection directory endpoints now translate any provider failure through the existing error normalizer. Credential and scope problems answer 400, rate limits 429, timeouts 504, and outages 502; 401/403 are deliberately never used, since the web client treats them as its own session expiring and would sign the operator out over a bad Slack token. Provider text still never reaches the client — only the bounded summary and a validated provider code such as `missing_scope`.
- Changed: The shared error classifier now recognizes the provider error codes that carry no matching English text of their own — `missing_scope`, `not_authed`, `token_revoked`, `token_expired`, `account_inactive`, and `ratelimited` — so they land in the right category instead of Unknown.

### 2026-09-01 — Connection form reordered and directory Browse picker — PR pending

- Changed: The add-Connection form now leads with Credentials, then the Connection name, then Connection settings, so the setup guidance flows directly into the tokens it describes.
- Changed: Slack allowlists are no longer gated behind a separate workspace-validation step. Every directory-backed allowlist is an ID field again, paired with a Browse control that opens a searchable multi-select of channels, people, servers, or roles; confirming it writes only the platform IDs. Slack loads its directory from the draft credentials on first open; a saved Connection browses its own directory. Manual ID entry remains available at all times.
- Changed: Connection settings are stacked full width rather than paired into two columns, for every platform. Directory-backed fields render as one bordered token field holding its chips, a compact ID input, and the Browse control, and the picker itself has room to breathe: a padded search box separated from the list, taller rows, and the selection count in the footer.
- Fixed: Directory suggestions never appeared, saved allowlist chips showed raw IDs instead of names, and the Slack workspace-validation control could never enable, because all three were keyed on snake_case plugin-schema property names. Responses are camelized in transit, so the keys are now camelCase.
- Fixed: When a directory read failed while editing a saved Connection, the picker reported a generic "could not load" and cached that failure, so reopening it never retried. It now shows the reason the API returned and re-reads the directory on reopen.

### 2026-09-01 — Pre-save Slack workspace preview — PR pending

- Delivered: A user can now validate submitted Slack draft credentials and load workspace channel/user candidates before creating the Connection. The preview is Agent-update/secret-manage authorized, returns safe directory entries only, and never persists the submitted credentials or creates a Connection. Slack allowlists stay gated until that workspace load completes, with a manual-ID alternative for advanced setup.

### 2026-09-01 — Expanded Slack sample manifest — PR pending

- Changed: The UI-local Slack sample manifest now includes the requested full bot-scope and event-subscription set, including app mentions, canvases, files, pins, reactions, and membership/channel events. This is a user-provided sample manifest rather than a statement of the minimum permissions consumed by the Communications plugin.

### 2026-09-01 — Local Markdown guidance and Slack sample manifest — PR pending

- Changed: The Slack sample manifest now lives in the web application beside its copy control rather than travelling through the platform catalogue API. It is static user guidance, not a provider capability or API contract.
- Changed: Slack, Discord, Telegram, and Teams setup guidance—including Teams' post-connection instructions—is now authored in the same Markdown subset. The shared renderer adds separation before subsequent headings so multi-section instructions remain scannable.

### 2026-09-01 — Markdown setup guidance — PR pending

- Changed: Provider-owned setup hints are now authored as Markdown and the Connection form renders their headings, ordered steps, links, inline code, and emphasis as structured UI. Slack and Discord setup guidance now use this format; the Slack app-management link is directly usable instead of appearing as unstructured prose.

### 2026-09-01 — Slack manifest import instructions corrected — PR pending

- Changed: Slack setup now gives the exact manifest-import sequence—open `https://api.slack.com/apps`, New App, From Manifest, paste the copied manifest, choose the workspace and Next, then Create. The copied manifest now matches the reviewed App Home, bot display name, organization deployment, Socket Mode, event, and scope configuration.

### 2026-09-01 — Discord Connection directory discovery — PR pending

- Delivered: Discord now advertises directory discovery and lists the bot's guilds plus a selected guild's message channels, active human members, and non-default roles through credential-scoped, ten-minute cached provider reads. Member enumeration follows Discord pagination and filters bot accounts; channel choices exclude non-message channels.
- Delivered: Discord Connection editing is server-first: choose a server in the Browse server control, then select its channels, users, and roles as removable settings tokens. Raw IDs remain accepted, including for multi-server allowlists. The connection setup guidance now calls out Server Members Intent as necessary when member suggestions are used.

### 2026-09-01 — Guided Slack and Discord Connection setup — PR pending

- Delivered: Slack and Discord Connection setup hints now give ordered, provider-specific instructions instead of scope/permission inventories. The Slack flow explicitly separates manifest import, manual `xapp-` Socket Mode token creation, bot installation/token retrieval, credential entry, and channel access; Discord covers bot creation, Message Content Intent, OAuth installation permissions, token entry, and Connection policy.
- Delivered: Slack setup includes a copyable manifest and documents the manual `connections:write` app-level-token step, which manifests cannot perform.

### 2026-09-01 — Connection setup candidates and Agent platform indicators — PR pending

- Delivered: Schema-backed multi-value Connection settings now use removable value tokens. Enter commits a value, typing or pasting comma-separated values commits each complete value, and the remaining text stays editable; raw IDs remain supported for every platform.
- Delivered: Slack Connections now expose Agent-update-authorized, credential-backed directory reads for accessible channels and active users. Editing a Slack Connection offers those candidates for the channel and DM-sender allowlists while persisting only their provider IDs; the cached Slack client remains the only provider API boundary.
- Delivered: Agent list and detail reads now carry their distinct active Connection platform keys, resolved through the same accessible-Agent predicates as the Agent collection. Agent cards and headers render those platform icons without issuing one Connection query per Agent.

### 2026-08-28 — Structured safe failure diagnostics — PR pending

- Changed: Connection and Delivery failures now pass through one structured diagnostic normalizer before persistence. Recent failure details retain a safe category, operation, HTTP status, provider error code, retryability, bounded retry-after value, and provider request ID without storing provider URLs, credentials, headers, bodies, or exception text. Legacy error projections remain redacted when no validated diagnostic envelope exists.
- Changed: The Connection details page's expanded Recent failure cards and Delivery transition details render the structured diagnostics, giving authorized Agent users actionable provider context while keeping the content-free journal boundary intact.

### 2026-08-28 — AF-273 — Journal filters, delivery lifecycle drill-down, and richer summary signals — PR pending

- Delivered: `GET .../journal` now accepts server-backed `since`/`until`, `stage`, `failed_only`, `retryable_only`, `direction`, and `delivery_id` filters, composed as SQL predicates in `CommunicationOperationalRepository.find_journal_page` against the existing Delivery join — routes and the service stay thin, and authorization is unchanged. `retryable_only` reads the live joined Delivery status rather than the historical Journal stage, so a Delivery Transition that has already been retried drops off the filter even though its `dead_lettered` entry remains in the Journal. The same endpoint now accepts `order=asc`, which combined with `delivery_id` serves one Delivery's complete lifecycle in chronological order — a read, not a new table. The Connection details page's transition rows link to this as "View delivery timeline".
- Delivered: The summary endpoint reports last successful provider connection, current error age, consecutive failure count, delivery success rate, and oldest pending Delivery age. The first three are deliberately unbounded by the diagnostics window — they answer "what is this Connection's current trajectory," not "what happened in the selected window" — while delivery success rate reuses the already-windowed delivery counts.
- Changed: Diagnostics now returns a server-grouped Connection health read model made from actual provider health transitions. It carries a windowed state timeline plus recent connection incidents, reconnect count, median connect time, longest outage, recovery outcomes, and safe causes; provider observation and policy-admission rows remain available only in the raw Journal because they are not connectivity states. The summary and Journal accept the same inclusive, maximum-90-day window contract.
- Changed: The Connection activity table gained a filter bar (time range, stage, direction, delivery ID, failed/retryable toggles) and a "Health signals" summary row. Journal stage/status text is now lowercased consistently before CSS capitalization, matching the existing stage-label convention instead of leaking raw uppercase enum values into the DOM.

### 2026-08-28 — AF-273 — Connection details page — PR pending

- Changed: Messaging settings now show each Connection's current observed status and compact actions. A dedicated Connection details page holds summary diagnostics, recovery controls, and a paginated Delivery transitions explorer. Summary diagnostics include capped safe recent failures and grouped provider-state history; Delivery transitions remain backed by the Journal endpoint. Failure cards expand to show safe error metadata, occurrence times, and associated Delivery IDs; eligible delivery retries remain available from the Delivery lifecycle. The compact view offers a manual status refresh; it reads the most recently recorded supervisor state and does not create a provider probe.
- Changed: Journal reads enrich Delivery Transitions from their linked live Delivery with direction and current status. The explorer presents inbound/outbound and status badges plus per-entry duration without storing duplicate or content-bearing facts in the append-only Journal, and does not expose provider error details for copying.
- Changed: Connection details now leads with an incident-oriented Connection health view—a state timeline, reconnect/connect/outage summary, and Recent incidents table—and keeps Delivery transitions as the primary activity table. Recent failures explain safe error details inline through collapsible cards; the raw connection-level Journal remains an API troubleshooting source rather than a page-level table. One diagnostics window drives the windowed cards and Delivery transitions; current provider state and freshness remain explicitly separate from that window.

### 2026-08-27 — AF-273 — Communication diagnostics and recovery controls — PR pending

- Delivered: An append-only, content-free Connection operation journal records provider observation, policy admission, delivery stages, connection health transitions, attempts, durations, bounded error metadata, dead-lettering, reconnect requests, retries, and successful delivery recovery. Slack, Telegram, Discord, and Teams now return typed admission dispositions (`accepted`, `bot_ignored`, `event_ignored`, `mention_required`, `user_denied`, `channel_denied`, and `malformed_payload`); only accepted envelopes create inbound Deliveries, while rejected admissions use a distinct `policy_rejected` journal stage. Provider observation and policy journal writes are best-effort: diagnostics persistence failures are logged but must not drop a consumed polling event or reject ingress.
- Delivered: Agent-scoped diagnostics expose provider connectivity separately from end-to-end delivery health, pipeline and delivery counts, current queue depth/oldest queued age, latency summaries, capped recent failures, and the latest 50 transitions without message content or credentials. Authorized users can request one Connection reconnect or retry one active dead-lettered outbound Delivery while preserving its message and idempotency identity. Outbound claims preserve ordering within a conversation, and provider adapters receive a stable opaque idempotency key on every retry; error summaries are allowlisted/redacted on both writes and reads, while the supervisor prunes rows outside the configured retention window.
- Changed: Connection health changes, dead-lettered Deliveries, requested retries, and successful recovery are registered as typed Organization-scoped Domain Events and projected through the existing Security Audit handler. Communications metrics expose status, outcomes, queue age/depth, latency, reconnects, and policy dispositions with no Organization, Agent, Connection, Conversation, or User labels.
- Changed: Delivery transition detail derives queue wait, processing time, and any scheduled retry from the live Delivery; raw payloads, provider identifiers, and identities remain excluded. Ordinary successful Connection events are compact rows, while failures, degraded state, and reconnect requests retain a focused drill-down.
- Follow-up: No bulk replay, org-wide dashboard, alert routing, or provider-specific recovery buttons were added.

### 2026-08-31 — AF-276 — Email as a communication platform — PR pending

- Delivered: A shipped Email Platform Plugin, the first platform reached at an address rather than through a per-Connection endpoint. Each Email Connection is allocated `agent+<slug>-<token>@<AGENT_EMAIL_DOMAIN>`, claimed on create and released on retirement or Agent deletion, with the local part never reissued. A Cloudflare Email Worker parses inbound MIME and posts to `POST /communications/v1/webhooks/email/inbound`, authenticated by a gateway-level shared secret because the Worker knows only the recipient address, never a Connection id. Replies are plain text, sent from the Agent's own address, threaded on the References root.
- Changed: `PlatformCapability` gained `MANAGED_ADDRESS`, which now also suppresses the per-Connection `webhook_url` — Email declares `WEBHOOK_INGRESS` only so `PlatformIngressSupervisor` parks it instead of polling, and the URL it implied was meaningless for a mailbox-addressed platform. `CommunicationPlatform` gained `EMAIL` so the platform-admin stats filter can see these Connections. `CommunicationConnectionRepository.create` takes an optional address allocator and claims inside the Connection's transaction, retrying local-part collisions in a savepoint. `Email`/`EmailClient` gained a per-message sender address, plain-text part, `Reply-To` and custom headers.
- Notes: Scope is **inbound and reply only**. `RuntimeReplyCreate` has no recipient field and `enqueue_runtime_reply` copies the location from the source inbound delivery, so an Agent structurally cannot address anyone who did not write to it first; a test pins this. Inbound email is untrusted text reaching the LLM, and unlike every other platform it needs no channel membership — mitigated by an allowlist that defaults to empty, an address Agent Barn never publishes, and the sender-only reply property.
- Notes: Cloudflare's send API returns no message id, so threads anchor on the References root rather than on our own `Message-ID`, which we can never learn. Email Workers cannot read SPF/DKIM/DMARC verdicts (cloudflare/workerd#6740); Cloudflare's MX rejects DMARC failures upstream, and sender trust beyond that is the Connection allowlist.
- Follow-up: agent-initiated ("cold") outbound needs a gateway path for an outbound delivery with no source delivery, plus a way for a runtime to invoke it — no tool or MCP surface exists today. Attachments, HTML replies, CC/BCC, processing feedback, and bounce handling are all unimplemented. The Worker deploys manually with `wrangler` and has no CI coverage. `prepare_communications_server` now exists, so the Teams provider webhook route can finally get the integration coverage this log recorded as missing.

### 2026-08-28 — AF-118 — Harden the Teams authentication path — PR pending

- Delivered: Inbound Bot Framework tokens are now bound to the activity they arrive with. `verify_inbound_jwt` requires the `serviceurl` claim and matches it against the activity's `serviceUrl`, ignoring trailing-slash and case differences. Without it a forged activity could name an attacker-controlled `serviceUrl`, which the plugin then uses as the base URL for outbound calls carrying the bot's token. A dedicated `api/tests/unit/test_msteams_client.py` drives the verifier with real RS256 tokens rather than patching it at the plugin boundary, covering audience, issuer, expiry and clock-skew leeway, malformed input, and the new claim binding.
- Changed: `TeamsAuthError` now derives from `ValueError`, so a rejected Azure credential reaches the Connection service's validation handler as a 400 instead of escaping as a 500 — matching every other plugin, whose credential rejection is already a plain `ValueError`. `TeamsPlatformPlugin.verify_webhook` translates it to `PermissionError`, the gateway's ingress contract, so a rejected webhook answers Microsoft with 401 instead of a 500 it would retry. The Bot Framework token cache is now keyed on a hash of the client secret alongside tenant and app id; keyed on tenant and app alone, credential validation — which runs through `acquire_token` — reported a rotated or revoked secret as valid until the cached token expired.
- Notes: Slack no longer declares `APPLICATION_PROVISIONING`. It never implemented the `build_app_package` seam, so the capability-driven download button introduced alongside the Teams package rendered on Slack Connections and failed with an unhandled `NotImplementedError`. The service now maps that seam's `NotImplementedError` to a 400 as well, so a future declare-without-implement degrades cleanly.
- Follow-up: The provider webhook route still has no integration coverage; the 401 mapping is asserted at the plugin seam only.

### 2026-08-27 — Communications on OpenClaw agents could never receive inbound messages — PR pending

- Delivered: `RUNTIME_API_URL` in the OpenClaw runtime Secret now points at port 18789, the port `openclaw gateway` actually binds, rather than 8080. The in-pod communications adapter posts inbound activities to that URL, so every inbound delivery to an OpenClaw agent failed with `ECONNREFUSED` and dead-lettered after five attempts — on Slack, Telegram and Discord as well as Teams. The pod reported healthy throughout and chat history still filled in, which is why it went unnoticed.
- Changed: The port is now a named `OPENCLAW_GATEWAY_PORT` constant in `api/domains/agents/builders/openclaw.py`. The gateway is deliberately _not_ moved onto the old value: `openclaw health` resolves the default port with no override flag, so pinning the gateway elsewhere breaks the health probe and leaves agents stuck reporting "initializing". Two tests guard both halves — that the adapter targets the constant, and that `start.sh` passes no `--port`.
- Notes: Found while testing Teams end to end, but not specific to it. Recorded separately because it fixes existing platforms rather than adding Teams behaviour.

### 2026-08-27 — AF-118 — Server-side Teams app package — PR pending

- Delivered: A new `build_app_package` Platform Plugin seam, declared through the existing `APPLICATION_PROVISIONING` capability, and a Teams implementation that produces a sideloadable app package server-side. `GET /agents/{agent_id}/connections/{connection_id}/app-package` streams the zip; the schema-driven Connection panel offers a download button for any platform declaring the capability, so no platform is hard-coded in the UI. The manifest uses schema v1.17, takes publisher/website/privacy/terms values from configuration, and derives a stable manifest id from the Connection id so re-downloading updates the tenant's existing app rather than registering a second one.
- Changed: `PlatformPlugin` gained the optional `build_app_package` seam, defaulting to `NotImplementedError` like the other opt-in seams. Package generation uses only the standard library, so no dependency was added; the two required icons ship as assets under `api/domains/communications/assets/`.
- Notes: An operator can install a bot into a team or group chat only through an app package — Azure's _Open in Teams_ covers personal scope alone — so this closes the last manual step that had no supported path. The package deliberately carries no credential material: the App ID it contains is public by design and appears in every Teams manifest. Publisher URLs are validated as `https` before packaging; reachability is not checked, so a misconfigured deployment pointing at an unreachable host is still rejected by Teams at upload time rather than here.
- Follow-up: The shipped icons are neutral defaults; per-Connection branding is not yet supported.

### 2026-08-26 — AF-118 — Resolve Teams channel names — PR pending

- Delivered: Teams now implements the `enrich_inbound` seam, resolving a channel's display name through the Bot Framework Teams extension (`GET {serviceUrl}/v3/teams/{teamId}/conversations`) when the inbound payload carries none. Results are cached per team, scoped by a hash of the acquired bot token so two Connections can never share a cached name — matching the existing Telegram and Discord scoping. `normalize_inbound` now records `team_id` from `channelData.team.id`, since enrichment sees envelopes rather than the provider payload.
- Changed: Nothing else. Lookup failures fall back to the envelope as normalized and never delay or reject durable acceptance, per the seam's contract. A name already present in the payload is preferred and never overwritten; direct messages skip the lookup entirely.
- Notes: This deliberately uses the **agent's own bot credentials, not Microsoft Graph** — the Teams extension requires only that the bot be installed at team scope, which it must be to receive channel messages at all. No admin consent or new permission is involved. Teams reports the default General channel with a null name so callers can localize it, and its channel id always equals the team id; that pair is labelled "General" rather than left blank.

### 2026-08-26 — AF-118 — Strip the agent's own Teams @mention — PR pending

- Delivered: Teams inbound normalization now removes the agent's own `<at>Name</at>` markup from the message text before persistence, matching Microsoft's documented guidance that the mention be stripped before the message is interpreted. Only the mention whose `mentioned.id` matches the connection's bot is removed; mentions of other people are preserved because they can be meaningful input.
- Changed: Nothing else. Slack is unaffected — its markup is `<@U123>`, an identifier rather than a display name, so it never reads as a person.
- Notes: Teams delivers channel and group-chat messages only when the agent is mentioned, so the markup was present on every one of them. Left in place it measurably degraded replies: an agent receiving `<at>Tommy</at> reply` answered "I don't see a message from Tommy to reply to", having read its own display name as a third party.

### 2026-08-26 — AF-118 — Teams round-trip fixes — PR pending

- Delivered: Teams outbound replies now send a complete Bot Framework Activity (`conversation`, `from`, `recipient`, `replyToId`) to `POST /v3/conversations/{id}/activities`. A minimal `{type, text}` body was rejected with `400 Bad Request` and dead-lettered after five attempts. `normalize_inbound` now also records the addressable Teams ids (`from_id`, `recipient_id`) in provider metadata, because `sender.id` holds the Entra object id used for policy matching and cannot address a reply. Conversations are now labelled: a named group chat uses `conversation.name`, a DM falls back to the sender's name.
- Changed: `ConversationService.list_threads` no longer uppercases the requested channel id. That was a Slack-era assumption — Slack ids are natively uppercase and Discord/Telegram ids are numeric, so uppercasing was a silent no-op for every shipped platform. Teams conversation ids are case-sensitive mixed case (`a:1mc8AgCtwYH7…`), so the lookup never matched and stored messages rendered as "No messages in this range". Exact matching is correct for all platforms; message writing already stored provider ids verbatim.
- Notes: Teams omits `channelData.channel.name` on ordinary messages — Microsoft documents it as sent only on channel modification events — so a team channel still displays its `19:…@thread.tacv2` id. Resolving it requires Microsoft Graph, which remains out of scope; DMs and named group chats are unaffected.
- Follow-up: Threaded channel replies send the raw conversation id including its `;messageid=` suffix, percent-encoded in the request path. That form has not yet been exercised against live channel traffic.

### 2026-08-26 — AF-118 — Microsoft Teams platform plugin — PR pending

- Delivered: A shipped Microsoft Teams Platform Plugin with schema-driven Azure credentials (App ID, client secret, tenant ID), the same channel/DM policy settings the other platforms expose, and a provider setup hint covering Azure Bot creation, secret retrieval, enabling the Teams channel, and pasting the Connection's webhook URL into the bot's messaging endpoint. Teams is the first plugin to use `WEBHOOK_INGRESS`: inbound activities are authenticated through `verify_webhook` against the Bot Framework JWKS, requiring the documented issuer and the Connection's own App ID as audience. Outbound replies use the Bot Connector API, threading through the reply-to-activity form.
- Changed: Nothing existing. Teams adds `skip_teams_token_validation` alongside the other per-platform validation switches and a new `api/infrastructure/msteams/` client for token acquisition, activity delivery, and inbound token verification.
- Notes: A Teams channel conversation id carries a `;messageid=` suffix on thread replies; the plugin splits it so one channel stays one conversation and the suffix becomes the thread id. Sender identity prefers the Entra `aadObjectId` and falls back to the Teams `29:` user id, because the object id is not present in every context.
- Follow-up: Teams app package (manifest) generation so operators do not hand-author a manifest to sideload the bot; no seam exists for it yet, and `APPLICATION_PROVISIONING` remains unconsumed.

### 2026-08-26 — Agent retirement releases Connection credentials — PR pending

- Delivered: Retiring (soft-deleting) an Agent now retires all owned Communication Connections in the same transaction, cancels pending and processing deliveries, clears credential identity material, and releases platform credentials for reassignment. Historical Conversation Messages remain preserved.
- Changed: Agent-owned Connection cleanup is explicit because a soft delete does not trigger the database foreign-key cascade.

### 2026-08-25 — Provider setup guidance — PR pending

- Changed: Platform descriptors now expose optional provider-owned setup hints in the schema-driven Connection form. Slack, Discord, and Telegram hints now document credential locations/formats, required scopes or Gateway intents, bot membership/visibility requirements, and provider-specific polling or privacy setup.

### 2026-08-25 — AF-272 — Restore communication sender/channel names — PR pending

- Delivered: An optional `enrich_inbound` Platform Plugin seam resolves missing sender and channel/DM display names through cached, credential-scoped provider lookups (Slack user/channel/DM directory, Discord user/channel lookups, Telegram chat lookups) before durable persistence. `CommunicationsGatewayService` invokes it once at the single point all three ingress paths (supervised provider ingress, driver events, webhook events) already share, so no route duplicates the call. A provider payload's own names are always preferred; enrichment only fills what's missing, and any lookup failure falls back to the envelope as normalized rather than delaying or rejecting acceptance.
- Changed: `CommunicationDeliveryRepository.accept_inbound` now backfills `sender_name`/`channel_name` on a duplicate provider delivery via `COALESCE`, so a retry can supply a name the first attempt lacked, but a duplicate can never clear a name already known. `ConversationRepository.upsert_messages` got the same `COALESCE` fix. Runtime outbound replies now inherit `channel_name` from their source inbound envelope's location. The Telegram chat-name cache key is now scoped by a hash of the bot token, matching Discord's existing per-token scoping, so two Connections can no longer share a cached name for the same provider-global chat/user ID. Message identity, delivery ordering/retries, and credential isolation are unchanged.
- Follow-up: none. Hermes/OpenClaw telemetry plugins intentionally remain untouched — they own Tool Call telemetry only; Conversation Message names are resolved solely at the Platform Plugin seam.

### 2026-08-24 — AF-272 — Bounded runtime claim backoff — PR pending

- Delivered: The shared Hermes/OpenClaw Communications adapter now exponentially backs off empty claim responses from 500 ms to a bounded 5-second cadence with jitter, then resets immediately after a delivery is claimed.
- Changed: Idle cadence is client-side; no new server/database polling loop or protocol version was introduced. Claim ordering, leases, retries, idempotency, and shutdown/error handling remain unchanged.
- Follow-up: Communications cutover slices are complete; next platform work can proceed at the Platform Plugin seam.

### 2026-08-24 — AF-272 — Slack processing feedback — PR pending

- Delivered: Accepted Slack messages receive an immediate 👀 reaction; claimed deliveries show a Slack assistant processing status; successful outbound provider delivery replaces 👀 with ✅; terminal runtime/provider failure clears status, removes 👀, and adds ❌.
- Changed: Added the provider-neutral processing-feedback capability and lifecycle seam. Slack's calls use existing `chat:write` and `reactions:write` scopes, target reactions by the canonical message timestamp, treat duplicate reaction state as success, and remain best-effort so feedback cannot alter durable delivery outcomes.
- Follow-up: Replace idle runtime claim polling with bounded long polling/backoff.

### 2026-08-24 — AF-272 — Slack mention and thread admission — PR pending

- Delivered: Slack channel messages now require a direct bot mention. The schema-driven `thread_mention_policy` setting supports conservative `every_message` admission and conversational `start_only` admission for unmentioned replies in Agent-owned threads.
- Changed: Slack ingress captures the bot user ID, rejects bot/edit events, and consumes only normalized `message` events to avoid duplicate `app_mention` deliveries. Thread ownership is resolved through persisted Connection-scoped Conversation Message state via the provider-neutral plugin admission seam.
- Follow-up: Restore provider-neutral processing feedback, then replace idle runtime claim polling with bounded long polling/backoff.

### 2026-08-22 — Hard cutover to communications plugins and gateway — PR pending

- Delivered: generic Agent-owned Communication Connections, multiple same-platform connections, the code-owned plugin catalogue, shipped Slack/Telegram/Discord plugins, credential encryption/fingerprints, safe read projections, complete schema-driven create/edit management, Agent-permission authorization, optimistic concurrency, retirement, connection-scoped conversation reads, durable delivery workers, supervised provider ingress with replica-safe leases, and runtime protocol adapters.
- Removed: the incomplete Microsoft Teams plugin and its legacy multi-tenant authentication path. A future Teams plugin must be designed around Microsoft's supported single-tenant identity model before it is shipped.
- Changed: migrated existing provider configuration and attributable messages, removed the single-platform Agent schema and native runtime transport branching, and replaced provider-specific Agent forms with schema-driven Connection management.
