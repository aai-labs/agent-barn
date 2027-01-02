# Silent contributors — change log

Status: Active
Epic: MDP-118 "Make Agents silent contributors in group chats"
Related context: [runtime and deployment](../../architecture/runtime-and-deployment.md#mention-gating), [Agents](../agents.md), [communications](../communications/CHANGELOG.md), [business value](../business-value.md)

An Agent listens in chosen shared channels without being mentioned, keeps the conversation as context, and posts only when it has something useful to add. Mentions are still required everywhere else. Ticket 1 delivers this on OpenClaw for Slack, Discord and Telegram; ticket 2 plans Hermes separately. Teams is out of scope until OpenClaw's Teams plugin supports room events.

## Current state

- Delivered: the PR 0 spike on OpenClaw 2026.8.2, recorded below. Discord keeps its "Require @mention" setting; PR 1's removal was undone before it shipped, and migration `16ac819db080` is a no-op. PR 3: OpenClaw turns unmentioned chatter into room events, and Slack Connections have Listen-in channels. PR 4: Discord Connections have Listen-in channels. PR 5: Telegram Connections have Listen-in groups. PR 5b: OpenClaw transcripts record replies in their inbound channel and thread, with sender and channel names. O1: unmentioned OpenClaw turns are limited to posting and web lookups. H1: the Hermes guard plugin core ships in the ConfigMap, not enabled. H2: it adds `post_to_room` and the per-turn rules, still not enabled. H3: it limits tools on listening turns and keeps them out of memory, still not enabled. H3b: Conversations records busy Hermes turns on every Hermes Agent. H4: listen-in rooms are live on Hermes. H5: Hermes reads recent messages in Slack listen-in channels. H6: image tests pin the private Hermes code the guard and observer rely on.
- In transition (branch `listen-in-tools`, not merged): listen-in turns use every tool unless an Owner or Admin lists the ones an Agent may use. Before release, list the Agents with listen-in channels on staging and production, since each gets every tool at its next start.
- In transition (branch `AF-626-listen-in-fix`, not merged): listening Agents check a room before posting, so they don't repeat each other or a person. The live round passed in Slack; next is one in a Discord channel.
- In transition: screening listen-in messages with a decision model before a turn. D0 (spike), D1 (the API's screen route) and D2 (both guards report every listening turn to it in shadow mode) are done; nothing acts on the answer yet.
- Next: deploy D2 and watch `agentbarn_listen_in_shadow_total` on real rooms. Then D3 skips screened-out turns, and D4 covers Bots, docs and a live round. PR 6, the end-to-end check with Agents built by the real builder, then closes ticket 1. PR 2 (a telemetry fix) was dropped after the spike.
- Blockers: none. Not verified: Hindsight memory on listen-in turns (the spike Agent had Memory off).

## Changes

### 2026-12-31 — AF-626 — Listening Agents stop repeating each other

- Found: with several Agents listening in on one channel, each answered the same question with much the same text.
- Added: just before a listening turn posts, both guards check what other Agents and people wrote after the message being answered. The post is refused if there is something, and the Agent is shown it. See [Avoiding repeated answers](../../architecture/runtime-and-deployment.md#avoiding-repeated-answers) for the rules and limits.
- Added: `POST` and `DELETE /ingest/v1/agents/{agent_id}/listen-in/posts`, the `listen_in_post` table (migration `8d3f5b1c7e42`), kept for 6 hours, and `agentbarn_listen_in_posts_total{outcome}`.
- Decided: people's replies count, not only Agents'. An Agent may try once more after being shown another Agent's post, so it can correct a wrong one. The live round kept this: no Agent repeated another in 10 questions. Answers to mentions are left for later.
- Decided: a check that fails never stops a post, so an API outage costs repeats, not answers.
- Changed: Runtime: both guards, so running Agents take part from their next restart. No new settings.
- Evidence: `test_listen_in_post_repository.py` (two Agents posting at once record one post), `test_listen_in_posts.py`, `test_communications_maintenance.py`, `test_hermes_listen_in_plugin.py` and `test_openclaw_listen_in_plugin.py`. Breaking the rules on purpose in each guard failed a test. The Hermes image contract still holds on v2026.8.19, but has no network, so it doesn't make the check.
- Live round: one Hermes and two OpenClaw Agents in one Slack channel on local k3d, and one OpenClaw Agent in a Telegram group. In 10 ordinary questions no Agent repeated another. With the API down the Agents still answered. An Agent sometimes adds detail after a person has answered.
- Fixed after it: on OpenClaw, the stored question and the shadow screen's message held text other plugins add to the prompt, including the Agent's Task list. Both now use only what the person wrote.
- Fixed after it: an Agent refused because of a newer, unrelated question answered that one in the wrong thread, even when told not to. Such a question no longer refuses a post or is shown.
- Fixed after it: on OpenClaw, a post that named another thread was checked against the run's own conversation. It is now refused.
- Fixed after a second Slack round: an OpenClaw Agent mentioned during a listening run posted without being recorded, so another Agent repeated its answer. The post is now recorded, and still never refused. Covered by unit tests, not repeated live.
- Fixed after review: on OpenClaw, a mention that arrived during a listening run was steered into it, and the answer was then refused, with the mention itself shown as the reason. Seen live in Slack. A mention in the run's conversation now ends its checks.
- Fixed after review, on OpenClaw: a Telegram target written `<chat>:<topic>` went unchecked; a question longer than 450 characters counted as an answer; and a post without text was rejected by the API, which left the rest of the run unchecked.
- Fixed after review: in a room with one conversation, such as a Discord channel, answers to two other questions could stop an Agent from answering its own. After a turn has been shown a post, only an answer to the same message stops it. Posts left out of a refusal, because more than 15 were new, no longer stop it either.
- Fixed after review: the Hermes check could take 6 seconds, 3 for reading the Slack thread and 3 for the API. Both now share 3 seconds, and the read gets at most half.
- Retested in Slack: stored questions held only the message, and unrelated questions sent seconds apart were each answered once, in their own thread.
- Not verified live: Discord, several Agents in one Telegram group, two Hermes Agents together, and the refusal of a post that names another thread.

### 2026-12-17 — Hermes listening turns show no "working" status

- Found: on staging, a Hermes Agent's Slack listen-in channel showed "is working" under every unmentioned message, including those it stayed silent on. Hermes starts its typing loop, which on Slack sets the assistant thread status, for every message it processes.
- Fixed: the Hermes guard marks the processing of a message whose turn will be listening, and that turn's `send_typing` does nothing. A turn that takes a mention, alone or merged with chatter, keeps its status.
- Evidence: guard unit tests for a listening turn, a mention, a chat outside the rooms, a mention merged with chatter, and wrapping once; the real-image contract on `nousresearch/hermes-agent:v2026.8.19` drives Hermes' own typing loop and fails without the fix.
- Open: OpenClaw starts typing immediately on message-tool-only turns, which room events are, and exposes neither typing to plugins nor a per-room setting; its `typingMode` is per Agent, and only `never` hides it, also on mentions. Not observed live yet.

### 2026-12-17 — Listen-in turns use every tool unless the Agent is limited

- Changed: a listen-in turn may use every tool the Agent has, instead of only posting and web search, so it can check a fact against the repository, tickets or APIs it was given. The listen-in prompt now says to check facts but never change anything on a message not addressed to the Agent. Decision: [Listening turns use every tool unless limited](../../adr/2026-12-17-listening-turns-use-every-tool-unless-limited.md).
- Added: [listen-in tools](../../architecture/runtime-and-deployment.md#listen-in-tools), a per-Agent list set by Organization Owners and Admins (`agent.listen_in.manage`) in the Agent's Messaging connections, shown once a Connection has listen-in rooms, with a "Post and web search only" preset. It applies at the next start (`pending_listen_in_tools`) and is audited as `agent.listen_in_tools.changed`. Bots are never limited.
- Added: on Hermes, anything that needs approval on a listening turn is denied without a prompt, as for a scheduled job; `send_message`, `clarify` and `text_to_speech` stay blocked, so the turn speaks only through `post_to_room`. OpenClaw has no command approvals.
- Changed: every existing Agent gets every tool at its next start (migration `3022bd9fb384` sets nothing). The guard change already shows running Agents as having an update.
- Known limit: Hermes skips the approval gate for a command pattern someone already approved in that session, so a listening turn in a Discord or Telegram room, which shares the room's session with mentions, can run a command a mention got approved earlier. With the Agent's command approvals off, or `/yolo` on for the session, nothing needs approval, so a listening turn runs flagged commands ungated; only a list limits it. If the guard cannot wrap Hermes' approval check, listening turns keep to web search and posting.
- Evidence: guard tests on both runtimes for the default, a list, an empty list, posting, Bots and, on Hermes, approvals and the spill limit with the longest list; builder tests; API integration and migration tests; Playwright tests for the tile. The Hermes image contract test (`hermes-base/test-image.sh`) runs Hermes' own `check_dangerous_command` on a listening turn in v2026.8.19: `git push --force` is denied without a prompt, and without the guard it asks for approval instead, which fails the test. The OpenClaw image contract (`test_openclaw_bots.py`, run on the local `openclaw-base:browser` image) validates a Parent's list beside a listening Bot, and rejects it without the guard's new `allowedTools` schema entry.
- Not verified: a live listening turn on either runtime with every tool.

### 2026-12-02 — MDP-118 D2 review fixes: what the screen reads

- Fixed: OpenClaw sent earlier mentions, without a sender, as recent messages, and when OpenClaw put a system-event block or thread note before the room-event line, it sent the whole prompt as the message, without its id. It now finds the `#<id> <sender>:` line anywhere in the prompt and takes only room events as earlier messages.
- Added: the earlier messages include the Agent's own posts, as `You`, on both runtimes, so a question it already answered doesn't read as unanswered. Only posts that reached the room count: a successful `message` call on OpenClaw, or a `post_to_room` call whose result was a success on Hermes. A listening turn's final text stays in the session but was never posted, so it is left out. Replies to mentions are not included, because history doesn't say which final texts were delivered.
- Changed: OpenClaw records a room-event run before reading it for the screen, and a failure to read it only skips the report. `before_agent_run` fails closed, so a throw there would have blocked the run.
- Known limit: the counts are not tamper-proof. Any Agent can send made-up `shadow` reports with its own ingest key; it only skews the fleet-wide counter, at its own cost. D3 settles this with the gate, either by deriving `posted` from Conversations or by limiting reports per Agent.
- Evidence: tests for room events and the Agent's posts (failed and non-posting calls left out) on both runtimes, the message after a leading block, and a run that can't be read keeping its tool limit. Dropping the failed-post check on either runtime, and removing the OpenClaw try/catch, each failed a test.

### 2026-12-02 — MDP-118 D2 review fixes, and mentions silenced on busy Hermes rooms

- Fixed (pre-existing since H1): on Hermes, messages that arrive while a session is busy are merged into one turn after the guard has classified each one, so every merged message left a stale classification queued. A later mention in that session took a stale "listening" flag and its answer was replaced with `NO_REPLY`. A turn now takes every queued classification up to the last message whose text is in its own, or the oldest one when none is; it is addressed when any of them addressed the Agent, and messages that never got a turn are dropped with it. The same queue now carries each message for the shadow screen, so merged turns report all their messages and later turns their own.
- Fixed: OpenClaw reported failed and aborted runs (`agent_end` with `success: false`) as turns that chose silence, a retried attempt reset what an earlier attempt had posted, and only `action: "send"` counted as a post. Now a failed attempt reports nothing, a run keeps its first attempt's state, and every message action that reaches the room counts.
- Fixed: the screen gave the decision model the default 60 seconds on the ingest process's thread pool, which every listened-to message in the fleet shares with Agent telemetry. `DecisionService.decide` takes `timeout_seconds`, and the screen passes 5.
- Fixed: the docs. The screen's module said screened-out messages never start a turn; Mention gating said OpenClaw's earlier messages are only room events and that messages go where the Agent's own model is, when Decisions go to OpenRouter on the platform key with sender names and the Agent's name and description. `docs/INDEX.md` now lists the screen.
- Evidence: the review reproduced each defect with the hook driver and scratch tests before the fix. New tests cover merged chatter before and around a mention, messages without a turn, the unmatched fallback, merged shadow reports, each posting action, failed and retried runs, and the timeout. Taking one classification per turn again, and treating a turn as listening when any message was, each failed the new Hermes tests; dropping the retry guard and the `success` check each failed an OpenClaw test.
- Not verified: on a live Agent. That a merged turn's `user_message` contains each message's ingress text was traced in Hermes v2026.8.19 (`_prepare_inbound_message_text` starts from the merged `event.text`). A turn whose text matches no queued message, such as a voice note turned into text, still takes the oldest classification, as before.

### 2026-12-02 — MDP-118 D2 — Shadow screen on both runtimes

- Delivered: when a listening turn ends, both `agentbarn-listen-in` guards send its message, the room's earlier messages and whether the turn posted to the screen route. The ingest process counts the screen's answer against what the turn did in `agentbarn_listen_in_shadow_total{screen, reason, posted}`, and logs each disagreement with the Agent and message id. Nothing acts on the answer. See [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating).
- Decided: report at the end of the turn, in one call, rather than screen at the start and report later. The screen gets the same inputs either way, and one call needs no state between two. A Prometheus counter rather than a table: D3's decision needs the counts, and a disagreement's content is already in Conversations by its message id. No switch to turn it off: it acts on nothing, and the cost is one decision call per listened-to message (about $0.00003, D0), billed to the Agent.
- What to watch: `sum by (screen, posted) (increase(agentbarn_listen_in_shadow_total[7d]))`. `silent` with `posted="true"` are posts D3 would lose; `speak` with `posted="false"` measure how often the listening turn overrules the screen, which decides whether D3 keeps its rules or only writes.
- Changed: Runtime: both guards; the runtime configuration digest changes, so running OpenClaw and Hermes Agents with listen-in rooms report an update. API: the screen route takes an optional `shadow`.
- Evidence: `test_openclaw_listen_in_plugin.py` (message parsing, Slack history, posts, failed or other runs' sends, Bot keys, failed reports) and `test_hermes_listen_in_plugin.py` (the same, plus compaction entries after the message). Breaking post detection, and making a Bot fall back to its parent's key, each failed a test on both runtimes.
- Not verified: on a live Agent. Hermes passing `conversation_history` and `user_message` to `pre_llm_call` and calling `post_llm_call` after `transform_llm_output` was read from v2026.8.19's source, not run; the image driver doesn't pin it yet. A Hermes turn that merged queued messages reported the wrong message; fixed in the review fixes below.

### 2026-12-02 — MDP-118 D1 — The API screens listen-in messages

- Delivered: `POST /ingest/v1/agents/{agent_id}/listen-in/screen` asks the Platform's decision model whether an unaddressed room message is worth a turn, and why. See [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating). Nothing calls it yet.
- Decided: one choice question with a reason per kind of contribution, not a yes/no question. Speak when the reasons together hold at least half the probability, so silence can't win just by being the single likeliest answer. The Agent's profile is its name and its pinned template's description. A failed decision answers `speak: null`, and the runtime then runs the listening turn as before: an outage costs turns but never silences the Agent.
- Decided: a turn the screen lets through still runs the current listening rules, so the model may still stay silent. Shadow data decides whether it becomes a writer only. Messages the screen skips will not count as Requests (D3).
- Evidence: `test_listen_in_screen.py`. Replacing the summed rule with the single likeliest answer failed the test for it.

### 2026-12-02 — MDP-118 D0 — spike: decision models as the listen-in screen

- Delivered: evidence only, no product code. 70 hand-labelled room messages, including injection attempts and Spanish and German messages, went through LiteLLM v1.108.6's `/v1/systemone` with the repository's `decisions.py`.
- Findings:
  - **Accuracy.** With the D1 wording, jev-1.14 got all 70 right and gpt-6-luna-decisions missed one: "thanks tom!" after a person's wrong answer. Answers were the same across three repeats. A yes/no question did worse: OpenAI spoke on 12 of 84 silent cases at 0.5, including both injection attempts. The first wording let both models offer to answer internal questions such as "who's on call this weekend?"; naming the Agent's lack of internal facts fixed that. The wording was tuned on the harder batch and then scored on it, and the cases were written by us, so real rooms will be harder. D2 measures them.
  - **Cost and latency.** About $0.00003 (jev) to $0.00004 (OpenAI) a message and 0.6–0.8 s p50, against $0.012–0.016 for an uncached listening turn (PR 0).
  - **OpenClaw 2026.8.2.** `before_agent_reply` returning `{ handled: true }` skips the model call after `admitUserTurn` has written the message to the transcript, so later mentions keep it as history. Prompt hooks, `agent_end` (Hindsight) and the observer's model events don't run for a skipped turn. That hook's context has no room-event flag or mention state, and the room-event marker reaches plugins only in `before_agent_run`, which is too late, so D3 needs its own test for a room event or an upstream field. Room events may flash a typing indicator before the hook. `before_agent_run` blocking drops the original text, and `before_dispatch` never records the message, so both lose context.
  - **Hermes v2026.8.19.** The only workable skip is not passing the message on in the guard's `handle_message` wrapper. `pre_gateway_dispatch` can skip, but plugin hooks are synchronous and it runs after the busy queue merges messages. A dropped message never reaches the transcript, so D3 buffers dropped messages per session and passes them as the next turn's `channel_context`. Awaiting the screen there is safe on Discord. On Telegram it can reorder text batches and delay the bot's later updates, so the call needs a per-session order and a hard timeout. The observer records the inbound row today only because plugins load alphabetically.
- Not verified live: everything in the two runtime findings comes from the installed source.

### 2026-11-07 — MDP-118 — Require @mention with Hermes listen-in

- Verified: on Hermes, Require @mention off and listen-in rooms work together. Hermes checks the mention per channel and free-response rooms bypass it, so other Discord channels answer every message while listen-in rooms stay guarded. No code change was needed; OpenClaw still refuses the combination, because its rule for unmentioned messages covers the whole Agent.
- Evidence: a builder test and an Agent start test through the service, both with the switch off and a listen-in channel. Breaking the builder's switch made both builder tests fail.

### 2026-11-07 — MDP-118 — Review fixes for the OpenClaw guard

- Fixed: the guard queued one classification per dispatched message and took one per turn, but a mention steered into a running turn and a command never start a turn, so a leftover entry shifted every later turn in the session (found in review). It now decides per run in `before_agent_run`, from the `[OpenClaw room event]` marker that OpenClaw puts in the run's last message (its runtime context), and blocks by `runId`. Nothing is queued, so nothing can drift.
- Evidence (OpenClaw 2026.8.2 source, embedded runtime): `before_prompt_build` runs before the room-event context is attached, so it can't see the marker; `before_agent_run` receives `hookMessagesForCurrentPrompt`, which ends with that context; older runtime contexts are stripped from history; tool calls carry the run's `runId`.
- Changed: an Agent with listen-in rooms no longer auto-threads its other Discord channels (decided with the reviewer's second point). OpenClaw drops `requireMention` in threads it auto-created, so untagged follow-ups there were room events outside any listen-in room. Listen-in rooms keep their threads; Agents without listen-in rooms are unchanged.
- Not verified live: one room-event message and one mention on a real Agent confirm the per-run marker.

### 2026-11-06 — MDP-118 — Keep Discord's Require @mention

- Changed: PR 1's removal is undone. Require @mention and listen-in are separate: the setting decides whether users must mention the Agent in every channel, and listen-in channels ignore it. The setting returns with its old default, on; the schema stays at version 2, and migration `16ac819db080` is now a no-op, so saved values on shared environments are kept.
- Changed: OpenClaw turns unmentioned messages into room events only when the Agent has a listen-in room. Without one, Require @mention off answers every message, as before PR 1.
- Added: OpenClaw applies one rule for unmentioned messages to the whole Agent, so saving a Connection is refused while Discord's Require @mention is off and any enabled listen-in room exists. Hermes enforces mentions per channel, so it allows both.
- Merged into AF-428: its `_listen_in_rooms` block is kept, and its listen-in guard builder test now passes a listen-in room, since room events need one.

### 2026-11-03 — MDP-118 O2 — OpenClaw memory and Slack context

- Fixed: with Memory on, Hindsight saved unmentioned room messages and recalled them on later turns. Live, Odin posted the Canberra correction a second time on an unrelated message, and "teal" reached memory. Memory-enabled Agents now list listen-in rooms in Hindsight's `statelessSessionPatterns`, with recall still on.
- Added: the first turn of a Slack room session reads up to 15 recent channel messages, as Hermes does since H5, because each top-level Slack message is its own session.
- Decided: Hindsight's own per-room setting rather than a per-turn block, which would mean altering the shared `agent_end` event. Setting `success` there would mark every listening turn as failed in the Connection Journal.
- Differs from Hermes: on OpenClaw, mentions in a listen-in room aren't auto-saved. Unmentioned messages in a Discord thread under a listen-in channel are still saved, because a thread has its own session key.
- Follow-up: the live OpenClaw round must be rerun on all three platforms, including whether `@bot remember X` still saves. The `4` reply to "remember Falcon" stays unexplained until then.

### 2026-11-03 — MDP-118 H7 — Hermes live round

- Result: passed on Slack, Discord and Telegram, on Hermes v2026.8.19 with Memory on and a Connection for each platform. Eric ran the builder's config with the load fix patched into its ConfigMap, ahead of the API redeploy.
- Observed: greetings, `ls /tmp` requests, "teal", "thanks" sent during a running turn, and unmentioned `/reset` all posted nothing. Each room got one Canberra correction, with no repeat. Mentions were answered. The Discord thread posted no listing. A blocked `terminal` call was recorded. Slack mention turns saw earlier channel messages.
- Memory: Hindsight holds Falcon and mentioned turns, but not "teal" or the Sydney message.
- Failed, not the guard: one Telegram reply was lost when Telegram's connection dropped (`send_path_degraded` after 2 retries). Conversations still shows it as OUTBOUND, because the observer mirrors the row on every ledger state. This is existing behaviour and needs its own ticket.
- Noted: the model twice called `post_to_room` on a mention, was refused, and then answered normally. "Write a story" was declined on all platforms as outside the Agent's role, which comes from its instructions, not listen-in.
- Not checked: `/background` in a listen-in room, the duplicate failure notice, and typing indicators.
- Next: redeploy with the load fix, then O2 for OpenClaw, where Hindsight saves unmentioned messages. Ticket 1 stays open until then.

### 2026-11-03 — MDP-118 H4 fix — The guard failed to load on a real Hermes Agent

- Fixed: Hermes discovers plugins while `run_agent` is still importing, so the plugin's import of `AIAgent` at registration failed and the gateway started without the guard, with free-response rooms answering every message. No message was sent to the room before this was caught. The memory guard now installs when the first turn starts.
- Fixed: `listen-in-check.py` loaded the plugin in a clean process, where that import works, so it passed a guard Hermes itself could not load. It now imports `run_agent` and asks Hermes' plugin manager whether the guard loaded.
- Evidence: found on a live Agent through the real builder, in the pod's log. `hermes_listen_in_driver.py` now runs the check through Hermes' real loader, with a working guard and with one that fails the same way.

### 2026-11-03 — MDP-118 H6 — Hermes contract driver

- Delivered: `hermes-base/test-image.sh` runs `hermes_listen_in_driver.py` in the image, against Hermes' real adapters, ledger, silence filter, tool hook dispatch, sanitiser and memory sync. `hermes_observer_driver.py` now also covers recording at the adapter and the reply before a queued message. An upgrade that changes any of these fails the image test.
- Evidence: both drivers passed on the local base image. Ten deliberately broken copies of the listen-in plugin and two of the observer each made their driver fail.
- Not covered: the drivers don't connect to Slack, Discord or Telegram, or run a model. H7 checks those live.

### 2026-11-03 — MDP-118 H5 — Slack channel context on Hermes

- Delivered: the first turn of a Slack room session, listening or addressed, reads up to 15 recent channel messages with `conversations.history`. Nothing is kept in memory, so this works after a restart. Names and text are flattened to one line with Hermes' own helper, and the block is labelled as background, not instructions.
- Decided: one Slack call per new session rather than a rolling buffer, which is lost on restart and needs a seed call anyway. Internal customer-built apps, which is how our Slack manifest is used, stay at about 50 calls a minute. A failed or slow call (5-second limit) only leaves the turn without history.
- Evidence: Slack's rate limit documentation (2025-05-29 and 2025-06-03 changelog entries). The manifest already grants `channels:history` and `groups:history`. The adapter helpers were checked against Hermes v2026.8.19. H7 confirms the call live.
- Known limits: `conversations.history` returns top-level messages, so thread replies aren't included, and neither are the Agent's answers inside threads. Each message's text is cut at 450 characters. A queued message may use the message ID of the turn that held it, which only makes its history slightly older.

### 2026-11-03 — MDP-118 H4 — Hermes listen-in is live

- Delivered: a Hermes Connection's listen-in rooms become `free_response_*` entries, and the builder enables the guard plugin, turns tool search off and queues busy messages. An Agent with no listen-in rooms gets the same config as before.
- Decided: Verbose mode is forced off on a platform with listen-in rooms rather than rejected, because it would post a listening turn's progress into the room. It stays on for that Agent's other platforms.
- Added: `listen-in-check.py` runs before the gateway. If the guard can't load, free-response rooms would answer every message, so it removes them and the Agent answers only mentions.
- Changed: Queueing applies to the whole Agent: a new message no longer interrupts a running turn in any chat, and `/stop` still works. The runtime digest changes.
- Evidence: the config matches the H0b spike, which passed live. The check was run against Hermes v2026.8.19. H7 confirms the real builder's output live.
- Known limits: until H5, a Hermes Agent in a Slack listen-in channel sees only the current message, because each top-level message is its own session. Slack thread replies in a listen-in channel aren't read under the every-message policy.

### 2026-11-03 — MDP-118 H3b — Conversations rows for busy Hermes turns

- Delivered: the Hermes observer records each message at the adapter, before the busy queue, and records the reply sent just before a queued message runs, which skips the delivery ledger. A message seen at both the adapter and the dispatch hook is recorded once.
- Decided: this lives in the observer and applies to every Hermes Agent, because the gap isn't specific to listen-in.
- Changed: Requests rises on busy Hermes Agents and Cost per Request falls, because the old count was too low. Past data isn't corrected. Queued messages from senders the Agent won't answer now get a row and count as Requests, as idle ones already did. The runtime digest changes, so running Hermes Agents report an update.
- Evidence: H0b found the gaps live (database rows against logs). The new patches were applied against Hermes v2026.8.19, where the method signature and attachment stripping matched.
- Known limits: queued messages have no Connection Journal timeline of their own. Hermes doesn't report the result of that reply's send, so a send that fails without raising still has an OUTBOUND row. H7 confirms the rows live.
- Follow-up: H6 pins the two new private Hermes points.

### 2026-11-03 — MDP-118 H3 — Hermes tool and memory rules

- Delivered: listening turns can use only `post_to_room`, `web_search` and `web_extract`, and a post right after a blocked tool is refused once, so a half-written message can't reach the room. Listening turns aren't sent to the external memory provider. Background review of a room's session can't write memory or skills. Addressed turns keep every tool, so `@Agent remember X` still saves. No behaviour changes yet: nothing enables the plugin until H4.
- Fixed: delegated subagents also fire `pre_llm_call`. They now keep their parent's turn instead of taking a queued classification, which would have silenced a subagent's answer and misclassified the next message.
- Evidence: spike H0b (review block and memory guard, live). Hermes v2026.8.19 code: the subagent platform value and hook arguments; Hindsight has no `on_session_end`, so the turn sync is its only automatic retain path. The plugin registered against the pinned image and patched the real `AIAgent`.
- Not verified: stored Hindsight rows, because local Hindsight was down during H0b; H7 re-checks them. Also `/background` in a listen-in room, which starts a turn without a classification and may come back silent; H7 checks it.
- Known limit: memory saved elsewhere, such as in DMs, is still loaded on listening turns, so the Agent can use it when it speaks in a room.

### 2026-11-03 — MDP-118 H2 — Hermes `post_to_room` and per-turn rules

- Delivered: a listening turn receives the rules for when to speak through `pre_llm_call`, and speaks only through the `post_to_room` tool, into its current room and thread. The tool refuses every other kind of turn. Posts pass through Hermes' final-response sanitiser and appear in Conversations through the delivery ledger. No behaviour changes yet: nothing enables the plugin until H4.
- Decided: one send attempt per turn, whatever the outcome. A rejected or timed-out send may have reached the room in part, because adapters split long messages, so a retry could double post. A failed post means silence, and is logged but not shown in the Connection Journal.
- Evidence: spike H0 and H0b live posts on Slack, Discord and Telegram. The sanitiser, ledger, `register_tool` and adapter `send` signatures were checked against the pinned image.
- Known limits: a crash between the send and the ledger write can lose the Conversations row, and a crash between the ledger's two writes can redeliver the post once. If a model ends a turn with a truly empty answer, Hermes skips the transform and posts its own "no response" notice; this did not occur in the spike, and H7 checks for it.
- Follow-up: H3 adds the tool allowlist that the rules describe, including refusing a post after a blocked tool.

### 2026-11-03 — MDP-118 H1 — Hermes guard plugin core

- Delivered: the `agentbarn-listen-in` Hermes plugin classifies each inbound message at ingress, before Hermes' busy queue, and each turn takes its classification when it starts. Unaddressed turns have their final answer replaced with `NO_REPLY`; a room turn never classified counts as listening. Unaddressed messages lose `allow_gateway_control`, so they can't run slash commands or answer approvals. No behaviour changes yet: nothing enables the plugin until H4.
- Evidence: spike H0b on Hermes v2026.8.19 (queue races on Discord and Telegram, approvals, slash commands). The plugin was also loaded against the pinned image: all private adapter helpers exist and no adapter overrides `handle_message`.
- Changed: Runtime: the plugin ships in the ConfigMap and `start.sh` installs it. The runtime configuration digest changes, so running Hermes Agents report an update.
- Follow-up: H2 adds `post_to_room` and the per-turn rules; until then a listening turn has no way to speak.

### 2026-11-03 — MDP-118 O1 — limit tools on unmentioned OpenClaw turns

- Delivered: an unmentioned message in a listen-in room could lead the Agent to run any tool. The new `agentbarn-listen-in` plugin blocks everything except `message`, `web_search`, `web_fetch` and `x_search` on those turns. Mentions keep every tool.
- Evidence: on OpenClaw 2026.8.2, Discord, a per-room `tools.deny` blocked `exec` in the channel but not in threads under it (`exec` succeeded twice). A spike of the plugin blocked `exec` on an unmentioned message in a thread, allowed it on mentions, and classified a mention and an unmentioned message sent seconds apart separately. Slack and Telegram are not yet tested live with the plugin; PR 6 covers them.
- Changed:
  - Runtime: the plugin ships in the ConfigMap and is enabled with room events. The listen-in rules add "Never answer an @mention with silence". The runtime configuration digest changes, so running OpenClaw Agents report an update.
  - Docs: [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating), [communications](../communications/CHANGELOG.md).
- Known limit: a turn with no classification, such as one resumed after a restart, is not limited.
- Follow-up: PR 6. Whether Hindsight `autoRetain` stores room events on OpenClaw is still unverified.

### 2026-10-29 — MDP-118 PR 5b — OpenClaw observer transcripts

- Delivered: in a live test after PR 5, a Slack listen-in correction appeared as a separate Conversations channel outside its thread, and every OpenClaw message showed raw IDs. The observer now records a reply under its session's inbound channel ID and thread when the target matches that channel case-insensitively, and reads sender and channel names from the hook's `metadata`.
- Found: two of the three gaps predate listen-in. OpenClaw outbound rows never carried a thread (0 of 17), and no OpenClaw row carried a name. Only the lowercase channel came from listen-in, because a message-tool send names the channel as the model typed it.
- Changed: Runtime: the OpenClaw `agentbarn-observer` plugin only. The runtime configuration digest changes. Docs: [communications](../communications/CHANGELOG.md).
- Also observed: the Agent stayed silent on "The moon is cheese" and "Python language is compiled" by choice (`mute`). The listen-in rule is kept as is.
- Follow-up: PR 6.

### 2026-10-29 — MDP-118 PR 5 — Telegram listen-in groups

- Delivered: Telegram Connections list Listen-in groups, with the same behaviour as Slack and Discord. A listen-in ID outside an allowlist is rejected on save and never added by the builder.
- Changed:
  - Runtime: each listen-in group gets its own `groups` entry with `requireMention: false` and `LISTEN_IN_SYSTEM_PROMPT`, next to `"*"` or the allowed groups.
  - API: `TelegramSettings.listen_in_chat_ids`. Hermes ignores it. The setup hint covers privacy mode for listen-in groups.
  - UI: none. Telegram has no group directory, so IDs are typed as for Allowed groups.
  - Docs: [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating), [Agents](../agents.md), [communications](../communications/CHANGELOG.md).
- Follow-up: PR 6.

### 2026-10-29 — MDP-118 PR 4 — Discord listen-in channels

- Delivered: Discord Connections list Listen-in channels, with the same behaviour as Slack. A listen-in ID outside a non-empty Allowed channels list is rejected on save and never added by the builder; with no channel list every channel may listen in.
- Changed:
  - Runtime: each listen-in channel gets its own `guilds["*"].channels` entry with `requireMention: false` and `LISTEN_IN_SYSTEM_PROMPT`, next to the `"*"` or allowed-channel entries. The guild entry stays mention-gated.
  - API: `DiscordSettings.listen_in_channel_ids`. Hermes ignores it.
  - UI: the Discord Connection form browses the chosen server's channels for Listen-in channels.
  - Docs: [Agents](../agents.md), [communications](../communications/CHANGELOG.md).
- Follow-up: PR 5 (Telegram).

### 2026-10-29 — MDP-118 PR 3 — silent-listening switch and Slack listen-in channels

- Delivered: Slack Connections list Listen-in channels. On OpenClaw the Agent reads every message there without a mention and posts only when it has something useful to add; elsewhere it still answers only when mentioned. A listen-in ID outside an allowlist is rejected on save and never added by the builder.
- Changed:
  - Runtime: every OpenClaw config sets `messages.groupChat.unmentionedInbound` explicitly (`room_event` with Slack, Discord, or Telegram, otherwise `user_request`). Each Slack listen-in room gets `requireMention: false` and the shared `LISTEN_IN_SYSTEM_PROMPT`. The runtime configuration digest changes, so running OpenClaw Agents report an update.
  - API: `SlackSettings.listen_in_channel_ids`. Hermes ignores it.
  - UI: the Slack Connection form browses channels for Listen-in channels.
  - Docs: [Mention gating](../../architecture/runtime-and-deployment.md#mention-gating), [Agents](../agents.md), [business value](../business-value.md) (listen-in messages are Requests), `CONTEXT.md` (Listen-in channel), [communications](../communications/CHANGELOG.md).
- Follow-up: PR 4 (Discord) and PR 5 (Telegram) reuse the same room shape.

### 2026-10-28 — MDP-118 PR 1 — retire Discord's Require @mention

- Delivered: Discord server messages always require a mention on Hermes and OpenClaw, so every platform shares one rule before listen-in channels arrive. Connections that had the setting off become mention-only at the Agent's next start.
- Changed:
  - Schema: migration `16ac819db080` strips `require_mention` from Discord Connection settings and stamps schema version 3. Its downgrade restores the former default, `true`.
  - API: `DiscordSettings` drops the field and discards it on read. The Hermes builder no longer takes `discord_require_mention`.
  - Docs: [runtime and deployment](../../architecture/runtime-and-deployment.md#mention-gating), [communications](../communications/CHANGELOG.md).
- Follow-up: remove the legacy-key discard once every replica runs schema version 3.

### 2026-10-28 — MDP-118 PR 0 — spike

- Delivered: evidence from one local OpenClaw Agent connected to Slack, Discord and Telegram, with a hand-edited config overlay. The Agent used `openrouter/z-ai/glm-5.2`.
- Changed: nothing in product code.
- Findings:
  - **Mechanism.** `messages.groupChat.unmentionedInbound: "room_event"`, plus `requireMention: false` on a room, turns unmentioned messages in that room into room events. The Agent's final text stays private, and it posts only by calling the message tool. Mentions keep normal replies. Rooms that require a mention are unaffected. This held on all three platforms.
  - **Config.** `openclaw config validate` and all three channel plugins accept the room-level keys. A listen-in room entry coexists with the `"*"` entry on Discord (channel) and Telegram (group); the wildcard still admits other rooms as mention-only.
  - **Per-room rules are required.** With only OpenClaw's built-in participation rule, the Agent answered small talk twice and stayed silent on a factual error. With a per-room `systemPrompt` listing when to speak (factual errors, missing context, risks, unanswered questions) and when to stay silent (greetings, small talk, thanks, messages aimed at others), it judged 14 of 15 listen-in messages correctly across the three platforms. The miss was one Telegram reply to "how are you?"; three later small-talk messages there stayed silent.
  - **Where posts land.** Slack posts in a thread under the triggering message. A Discord mention auto-creates a thread. Silent turns show no reaction; mentions keep the ack reaction.
  - **Slack "Start only".** An unmentioned reply in a thread the Agent joined is still a normal request, not a room event, so the Agent answers questions in its own thread and declines bare acknowledgements. Mention-only channels behave as before.
  - **Conversations.** Only messages that really reached the platform are recorded as outbound, so silent turns leave no outbound row. The planned telemetry fix (PR 2) is dropped.
  - **Cost.** Every listen-in message runs a full model turn of about 22–25k prompt tokens, even when the Agent stays silent: about $0.0005 with a cache hit and $0.012–0.016 without on this model. Each such message also counts as a Request.
  - **Config persistence.** `init-openclaw.js` deep-merges `messages` into the config persisted on the volume, so the builder must always write `unmentionedInbound` explicitly rather than omit it.
  - **Unrelated bug found.** Changing a native Connection while an OpenClaw Agent is still on its first start leaves a migration lease on the volume. The next start crash-loops until the 300-second lease expires, because the stale-owner check only matches the same hostname.
- Follow-up:
  - PRs 3–5 write the per-room `systemPrompt` for every listen-in room and always write `unmentionedInbound`.
  - The first-start crash loop goes to a separate ticket.
