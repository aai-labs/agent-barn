# Web Chat refresh — change log

Status: Active
Epic: Web Chat refresh (no ticket yet)
Related context: [Web Chat](../web-chat.md), [runtime and deployment](../../architecture/runtime-and-deployment.md), [Communications change log](../communications/CHANGELOG.md)

## Current state

- Delivered: older messages and chats load page by page; stopping or archiving no longer sets up Web Chat on an Agent nobody has chatted with; the chat stream resumes from what the tab already shows; the chat list updates without a reload; archived chats are listed, open read-only and can be restored; Stop halts the runtime's work on both runtimes, though on OpenClaw a command already started still finishes; Hermes answers appear while they are written; the working line says what the Agent is doing; messages carry files; new chats get generated titles; a rail beside the chat jumps to the viewer's own messages; on a phone the chat list opens in a sheet, and below the desktop layout it also shows in the section menu.
- In transition: none; the PR review's fixes are delivered.
- Next: none planned.
- Blockers: none.

## Changes

### 2026-12-30 — A reply after a file tool that changed nothing

- Fixed: an OpenClaw Agent asked to save a file that already had the same content ended without a reply, and the chat showed the message as failed. It now replies ([turns that change no file](../../architecture/runtime-and-deployment.md#turns-that-change-no-file)).
- Changed: when a turn ends without a reply, the chat says the Agent may have done the work and to check before sending the message again.

### 2026-12-10 — AF-545: connection links as cards

- Added: an Agent's link to add or replace one of its API connections shows under its message as a card instead of the bare link, with the service's name and base URL, a note that the key is entered in Agent Barn and never in chat, and **Add key** or **Replace key**. The button opens the connect page's form in a dialog over the chat, with the page's permission checks. Links to another Agent, Organization or host stay plain links; Slack and other channels keep the plain link to the page. See [Connecting from chat](../integrations.md#connecting-from-chat).

### 2026-12-10 — The chats in the top bar's section menu

- Changed: below the desktop layout, while Chat is open, the section menu in the top bar lists the chats and New chat above the Agent's sections. On a phone they were reachable only from the small "Chats" button in the chat's header.

### 2026-12-08 — Review fixes: reopening a chat, lease watchdog

- Fixed: reopening a chat while the chat-list stream was down reused its cached archive state, so a chat archived elsewhere could be sent to. Opening a chat now always reads it again and stays read-only until that read succeeds.
- Fixed: a slow renewal response could keep a lost claim's turn running past the lease; a watchdog now stops it when the lease runs out, independently of the renewal.

### 2026-12-08 — Review fixes: failed archive refresh, Stop at lease expiry, Restore title errors

- Fixed: a chat archived in another tab stayed writable while its archive state was read again, and after that read failed; it is now read-only until the read succeeds. A chat-list update that lists the open chat confirms it in place, so replies do not disable the composer.
- Fixed: two renewal timeouts could delay a lost claim's stop well past the 120-second lease; the renewal wait and timeout are now cut to the lease's time left.
- Fixed: a failed title request after Restore committed made Restore report an error and skip the chat-list wakeup; it is now best effort, as on Send.

### 2026-12-08 — Review fixes: Stop recovery, resume cursor, archive changes in other tabs

- Fixed: when stopping a turn's runtime work failed, the adapter never tried again; it now retries at each renewal that still reports the cancel, and stops a turn whose claim is lost (a renewal answers that it is gone, or none succeeded for the 120-second lease).
- Fixed: leaving Chat and coming back forgot which messages the tab knew only from its own send, so the stream could resume past messages sent from elsewhere; a replayed older message was also placed after a newer pending one and hid Stop. The tab now keeps this with the loaded messages and places messages in time order.
- Fixed: a rename, archive or restore that left the newest 100 chats unchanged sent other tabs nothing, and they reloaded only the active list. These now always send the list (new `threads_changed` wakeup), and each list reloads the archived chats and the open chat's archive state.
- Fixed: a chat opened by its URL could be sent to before its archive state was known; sending now waits for it.
- Fixed: a title request that failed after a message was accepted failed the send, so a retry delivered it twice; the send now succeeds. Reading one chat moved to `GET threads/{thread_id}/details`, so a chat named `stream` no longer reads as the chat list stream. A Restore that lands while the title job reads the chat as archived no longer loses the job.

### 2026-12-08 — Chat header and messaging setup card

- Changed: the Chat tab's header no longer labels Web Chat "Experimental".
- Changed: the "Messaging setup" card, shown above every Agent section while the Agent has no Connection besides Web Chat, is left out on the Chat tab; the other sections still show it.

### 2026-12-08 — The open chat's archive state read from the API

- Delivered: `GET .../web-chat/threads/{thread_id}/details` (`activity.read`) reads one of the caller's chats, archived or not, without creating the Web Chat Connection, and every chat row now carries `archived`. `operations-v1.json` gains the route.
- Fixed: the Chat tab knew a chat was archived only from the first 100 archived chats it had loaded, so an older archived chat opened by its URL could be sent to, and an archived Main beyond them still opened by default. The tab now reads Main and the open chat from the new route.

### 2026-12-08 — Live updates kept while older messages load, and stream resume

- Fixed: "Load earlier messages" stored pages built from the chat as it was when the request started, so a message or status change the stream delivered while the older page loaded disappeared until the next reload. The older page is now added to the chat as it is when the page arrives.
- Fixed: after this tab sent a message, a stream reconnect resumed from that message, so messages sent from another tab while the stream was down, which are older, were never shown. The tab now resumes from the newest message it has had from the history or the stream, or its earliest unsettled message when that is older, and ignores messages it has only from its own send.

### 2026-12-08 — Attachments removed or retried during Send

- Fixed: a file removed while Send waited for its upload was still sent, because the composer's attachment took the uploaded file's id and the chat library leaves out removed files by the composer's id. The attachment now keeps the composer's id, and the Chat tab looks up the uploaded file's id when it sends the message.
- Fixed: when one upload failed while Send waited for it, the files that had uploaded could not be sent again: each lost its upload record as soon as it finished, so the retry failed with "did not upload". The records now stay until the message is sent, or the file is removed.

### 2026-12-08 — Chat list wakeups and title requests from sending

- Fixed: renaming, archiving or restoring a chat sent no wakeup, so another tab's chat list kept the old state until something else changed it. Each now wakes the chat list stream.
- Fixed: reading the chat list (`GET threads` or `GET threads/stream`, both `activity.read`) asked the Agent's model for titles, a billed call a read-only Member could cause. Only sending a message or restoring a chat (`agent.update`) asks now. The send queues a job 10 seconds later that waits for the Agent's first reply while a turn is still pending or running, for up to 15 minutes, instead of the list asking once a reply existed.
- Fixed: a chat archived while its title was queued kept a request nothing would take again, so after a restore it never got a title. The job now drops the request when it finds the chat archived, or when the turn ends without a reply, and restoring or the next send asks again.
- Changed: a chat that wanted a title when this shipped and has a reply but no request is titled on its next send or restore, not when the list is read.
- Verified live on local k3d (OpenClaw `2026.8.2`): a new chat whose first turn ran `sleep 30` was requested at send, replied about 54 seconds later, and was titled 85 seconds after the send, at the job's 80-second check.

### 2026-12-08 — OpenClaw tool status for each Bot

- Fixed: on an OpenClaw Agent with Bots, every adapter tried to listen for tool status on port `8083`, only the first to start could, and the `agentbarn-live` plugin posted every agent's tools there, so the other agents' Web Chat turns showed no tool status. Each Bot's adapter now listens on `8110 + slot`, and the plugin posts a tool to the adapter of the agent its session key names, from the ports the builder writes into its config.
- Changed: the adapter's OpenClaw listener and routing moved into `communications_live_events.py`, shipped beside the adapter on OpenClaw pods, so the adapter is under 1,000 lines. Running Agents pick this up on Update or restart.
- Verified live on local k3d (OpenClaw `2026.8.2`) with a Bot in slot 1: the pod listened on `8083` and `8111`, the gateway config mapped the Bot's id to `8111`, and Web Chat turns sent to the Parent Agent and the Bot at the same time, each running `sleep 40 && echo <name>-marker`, both showed `Running exec: …` while running; only the Bot's chat showed its `process` poll. Both ended `SUCCEEDED` with their own marker.

### 2026-12-08 — Stop holds when its signal is missed

- Fixed: a Hermes turn stopped before its run started still started the run, and stopped it only once Hermes returned the run id. The adapter now checks before `POST /v1/runs` and completes the turn as `CANCELLED` without calling Hermes.
- Fixed: a Stop whose signal was lost, because the runtime's control stream was down or Redis failed to publish it, left the runtime working. The lease renewal now answers `{"cancel_requested": bool}`, and the adapter renews every in-flight claim as soon as the control stream reconnects, else at the next 60-second renewal, and stops the turn when it was cancelled.
- Fixed: OpenClaw turns never renewed their 120-second claim, so a turn running longer stopped showing tool status. The adapter now renews it every 60 seconds while the turn runs, as it does for Hermes.
- Changed: the Web Chat and runtime documents now say that on OpenClaw, Stop aborts the run and its model calls, but a command the run already started keeps running until it ends, as the earlier live check found.
- Verified live on local k3d (Hermes `v2026.8.19`, OpenClaw `2026.8.2`), stopping a turn running `sleep 90 && echo finished > <file>` while Redis was scaled to zero, so the API logged the cancel signal's publish as failed. Hermes ended the turn as `CANCELLED` at its next renewal, 50 seconds after Stop, and never wrote the file. With the communications pod also restarted, the reconnect caught it 36 seconds after Stop, before the next renewal was due, and again the file was never written. OpenClaw ended the turn at its first renewal, 48 seconds after Stop. An OpenClaw turn running `sleep 130 && date` still posted a tool status 148 seconds in, past its 120-second claim, and then its reply.

### 2026-12-07 — Older history and Connection fix

- Delivered: `GET .../web-chat/messages` takes `limit` (1–500) and `before_id`; `before_id` with `after_id` is `422`. `GET .../web-chat/threads` takes `limit` (1–100) and `before_message_id`, and each chat carries `last_message_id`. The Chat tab loads 100 messages and 100 chats at a time with "Load earlier messages" and "Show more".
- Changed: Stop and archive return `204` without creating the Web Chat Connection when it does not exist; rename still creates it. The unused `WebChatMessageAccepted` model is removed. [Web Chat](../web-chat.md) is the feature document.
- Follow-up: stream resume and the live chat list.

### 2026-12-07 — Stream resume and live chat list

- Delivered: `GET .../web-chat/stream` takes `from_id` and replays that message and every later one instead of the newest 500. New `GET .../web-chat/threads/stream` sends the caller's newest 100 chats on connect and again whenever a wakeup changes them. The Chat tab reconnects from its earliest unsettled message (else its newest), and its chat list follows the new stream instead of reloading after each send.
- Fixed: on a chat with more than 100 messages, the stream's newest-500 replay added messages the tab had not loaded after the newest ones; resuming from `from_id` replays only loaded or later messages.
- Changed: the resume cursor is inclusive (`from_id`), not `after_id` as planned, so a chat whose first loaded message is still pending also resumes without a gap.

### 2026-12-07 — Archived chats and restore

- Delivered: `GET .../web-chat/threads?archived=true` lists the caller's archived chats, most recently archived first, including renamed chats with no messages, paged with `before_thread_id`. New `POST .../web-chat/threads/{thread_id}/restore` (`agent.update`, `204`). The chat list has an Archived section with Restore.
- Changed: the archive confirmation points to the Archived section instead of saying a new message brings the chat back. Web Chat routes answer `422` through `HTTP_422_UNPROCESSABLE_CONTENT`, the constant Starlette no longer deprecates.

### 2026-12-07 — Stop that stops the runtime

- Delivered: a cancel stops the turn's runtime work. Hermes: the adapter calls `POST /v1/runs/{run_id}/stop`, right after `POST /v1/runs` returns when the cancel came first. OpenClaw: the adapter closes the turn's blocking `/v1/chat/completions` connection, which aborts the run. A turn cancelled before its runtime call starts skips the call, and a cancelled turn completes as `CANCELLED` instead of as a runtime failure. Running Agents pick this up on Update or restart.
- Verified live on local k3d (Hermes `v2026.8.19`, OpenClaw `2026.8.2`), stopping a chat while the Agent ran `sleep 150 && echo finished > /tmp/stopcheck.txt`: Hermes interrupted the command in the same second (`exit_code` 130), the file was never written, and no reply followed. OpenClaw ended the run as `aborted` about 8 seconds later and made no further model calls, but the command it had already started kept running and wrote the file when it finished.
- Follow-up: OpenClaw does not kill a command already running when its run is aborted.

### 2026-12-07 — Archiving the open chat

- Fixed: archiving Main chat left it open and still listed, so the next message restored it. Archived Main chat now leaves the list, and the tab opens on the most recent chat, else a new one. Archiving any open chat opens the next chat in the list, else a new one.
- Delivered: choosing a chat in the Archived section opens it read-only, with a "Restore chat" bar instead of sending.
- Unchanged: the API still restores an archived chat when a message is sent to it; only the Chat tab stops offering that.

### 2026-12-07 — Answers appear while Hermes writes them

- Delivered: `communication_delivery.live_text` (migration `5f9b1bdba5cd`) holds the answer a runtime is still writing. New runtime route `PUT /communications/v1/agents/{agent_id}/deliveries/{delivery_id}/live` stores it only for the Agent's unexpired, uncancelled claim and publishes `message_changed`; a reply or completion clears it. Claims carry `live_updates`, set only by Web Chat. The Hermes adapter sends `message.delta` text at most twice a second and starts over after a tool call, subagent event or approval request. Web Chat messages carry `live_text`, and the Chat tab shows it as the Agent's reply until the stored reply replaces it. Running Hermes Agents pick this up on Update or restart.
- Changed: the plan's `live_updated_at` column was left out, since nothing reads it. A reply now also publishes `message_changed` for the message it answers, so the live text and the reply change together.
- Verified live on local k3d (Hermes `v2026.8.19`): a 900-word answer made 11 live-text writes, all `204`, before its reply and completion; the Chat tab showed the text growing mid-sentence with Stop available, and the stored reply then showed once, with no leftover live bubble.
- Unchanged: OpenClaw sends only the whole reply; its streaming chat completions can fail a turn when the runtime replaces text it already streamed.

### 2026-12-07 — The working line says what Hermes is doing

- Delivered: `communication_delivery.live_status` (migration `8c4e2a7d91f3`). The runtime live route now takes `{"text", "status"}`, each nullable, and replaces both; a reply or completion clears both. On a tool call or subagent event the Hermes adapter sends at once: the text written since the last step becomes the status, else the step's progress line, whatever `verbose_mode` is. Web Chat messages carry `live_status`, and the Chat tab's working line shows it instead of "is working". Running Hermes Agents pick this up on Update or restart.
- Fixed: text Hermes wrote before a tool call ("Let me check my role scope first…") showed as the answer, then vanished, because Hermes' final reply holds only the text written after the last tool call. That text now shows in the working line, and the answer bubble shows only the text being written.
- Changed: the plan wrote a status only for tool and subagent progress lines; the text before a tool call takes precedence, since it says the same in the Agent's words.
- Verified live on local k3d (Hermes `v2026.8.19`), asking for three tool steps with a sentence before each: the working line showed each sentence and then "Running terminal: date", six live writes were all `204`, and the answer bubble held only the final summary, which the stored reply then replaced. When Hermes starts two tools at once, the second tool's line replaces the sentence within a fraction of a second.
- Unchanged: OpenClaw shows no status; its HTTP stream carries no tool events.

### 2026-12-07 — The working line says which tool OpenClaw is running

- Delivered: a new OpenClaw plugin, `agentbarn-live`, loaded on every OpenClaw Agent, forwards each tool a run starts, with its session key, to the runtime adapter on `127.0.0.1:8083`. For a Web Chat turn the adapter sends that tool's progress line ("Running exec: date") as the live status through the live route; the turn closes when OpenClaw's blocking call returns, before the reply. Running OpenClaw Agents pick this up on Update or restart.
- Changed: the plan also forwarded OpenClaw's answer text and narration. OpenClaw `2026.8.2` holds all assistant text until the run ends whenever a loaded plugin has a `before_agent_finalize` hook, and `agentbarn-tasks` has one, so that text would arrive only after the turn closed. OpenClaw turns therefore show tool lines and then the whole reply, and have no live text. The plugin sends its posts in order through a queue instead of the planned 250 ms text timer, since only tool starts are sent.
- Verified live on local k3d (OpenClaw `2026.8.2`): OpenClaw names the run's session `agent:main:` followed by the adapter's key. Two commands run one after the other showed "Running exec: sleep 8 && date" and then "Running exec: sleep 8 && hostname", each for as long as it ran, and the stored reply replaced the line. Stop during a 40-second command ended the run as `aborted` and the Delivery as `CANCELLED`, with no reply. A debug run showed that OpenClaw's final reply leaves out the text written before a tool call, as Hermes' does.
- Follow-up: the Agent's own Task tool shows as the bare name `agentbarn_task` while it runs; it has no friendly progress line on either runtime.

### 2026-12-07 — Files in messages

- Delivered: `POST .../web-chat/messages` takes up to 10 `attachment_ids`, each a `READY` file of the Agent, and each message lists its `attachments` with `available`. The Agent's prompt lists each file with its id and the `agentbarn-artifacts retrieve` command. The Chat tab's composer uploads files as they are chosen, and sent files show under their message as download chips, or "Unavailable" once expired or deleted.
- Changed: the files travel in the inbound envelope's `attachments`, not `provider_metadata` as planned, since `provider_metadata` holds only scalar values. A message may now have empty text when it carries files.
- Verified live on local k3d (Hermes `v2026.8.19`, OpenClaw `2026.8.2`): a CSV attached in the Chat tab uploaded on choosing it, and each Agent fetched it and answered with a value found only in the file. After the file was deleted from the Agent's Artifacts tab, its chip under the message showed "Unavailable".

### 2026-12-07 — Generated chat titles

- Delivered: `web_chat_thread.title_wanted`, `title_requested_at` and `generated_title` (migration `3d7a9e2c5b14`). Sending a chat's first message marks it; once the Agent has replied, reading the chat list requests a title once and queues `web_chat.generate_title` on the new `web_chat_titles` queue. The worker asks the Agent's model, billed to the Agent's key, for a title of at most six words from the first message and first reply, and wakes the chat list. A custom name wins; a failed call keeps the first-message title.
- Changed: titles are generated only for chats started after this change, by the user's decision, so opening a Chat tab never bills a title for every existing chat. The plan's `title_requested_at` alone could not tell new chats from old ones, hence `title_wanted`.
- Verified live on local k3d (Hermes `v2026.8.19`, OpenClaw `2026.8.2`, both on Z.ai GLM 5.2): a new chat on each Agent was titled within seconds of the reply ("Sourdough starter holiday care tips", "Explaining recursion to a ten year old"), and the open chat list showed the title without a reload. Of the 19 Web Chat chats in the database, only those two were marked and titled; the older ones kept their first-message titles.

### 2026-12-07 — Titles type in

- Delivered: a chat title that changes while the chat list is shown types in a character at a time instead of replacing the old text at once, including a generated title arriving after the reply. Titles shown when the list first loads do not animate, and with reduced motion the title switches at once. No new dependency.
- Verified live on local k3d (Hermes): in a new chat the title typed in twice, first from "New chat" to the first message and then, after the reply, to the generated "Latte vs Flat White Difference", with no reload.
- Dropped: thumbs up/down feedback on replies, by the user's decision; search is the last planned change.

### 2026-12-07 — File chips on the shared Attachment primitives

- Fixed: the composer and message file chips are built from the shared Attachment primitives (`web/src/components/ui/attachment.tsx`), as `docs/guidelines/webapp.md` requires, with the file-kind icons from Artifacts. The composer chip now lives in the Agents feature and reaches the vendored assistant-ui thread through a `ComposerAttachment` component slot, like its `UserMessage` override, instead of being written into the vendored file. Labels and behaviour are unchanged; a failed upload shows as an error chip that can still be removed.
- Verified live on local k3d (Hermes `v2026.8.19`): a 70 KiB CSV attached in the Chat tab showed "Uploading…" and then its size, with a CSV icon and Remove; after sending, the chip under the message was labelled "Download q3-report.csv", and Colin answered with the file's line count. After the file was deleted from the Artifacts tab, the chip showed "Unavailable" in the dashed style with no download. The failed-upload chip was checked only in Playwright.

### 2026-12-07 — Jump to your messages

- Delivered: the open chat has a rail of ticks at its left edge, one per message the viewer sent among the loaded messages, shown from two messages up when the pane has room beside the message column. Hovering or focusing a tick previews the message (its file names when it has no text), choosing it scrolls that message to the top of the chat and keeps its tick current until the viewer scrolls; otherwise the tick for the message in view is current. It is a `nav` labelled "Your messages"; only the current tick is a tab stop, and the arrow keys, Home and End move between ticks. With reduced motion the jump is instant. UI only; no new dependency.
- Changed: this replaces the planned search, by the user's decision, modelled on the in-chat navigator the user pointed to in ChatGPT. Messages off screen are laid out at an estimated height until shown, so a jump checks where it landed once scrolling stops and corrects it; a wheel, touch, pointer or key press in the chat cancels the correction.
- Verified live on local k3d (Hermes), in Colin's Main chat with 13 sent messages: the rail showed 13 ticks with the newest current on opening; choosing "Hello" and a message in the middle put each 16px from the top with its tick current; focusing a tick showed its message in the tooltip, and the arrow keys, Home and Enter moved and jumped; at a 700px chat pane the rail was hidden. A first build marked the next short question current after a jump, which led to keeping the chosen tick current until the viewer scrolls. In headless Chromium, jumps of up to about 7,000px landed 16px from the top within 1.5 seconds.

### 2026-12-07 — Chat tab on a phone

- Fixed: under 640px the Chat tab's chat list sat beside the chat at 224px, which left the composer 34px wide on a 390px screen. The list now opens in a bottom sheet from a "Chats" button in the chat's header and closes once a chat is opened or started, so the chat takes the panel's width. The header drops the avatar and subtitle, and the live-updates and Share labels collapse to their dot and icon. The chat options button, shown on hover, now also shows on touch screens.
- Verified live on local k3d at 390px with touch emulation: the composer was 259px wide, the header showed the Chats button, the truncated title with its badge underneath, the live dot, Share and Maximize; the sheet listed every chat with its options button showing, and choosing one closed the sheet and opened it. At 768px the list stayed beside the chat with no Chats button.
