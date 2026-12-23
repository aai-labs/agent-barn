# Web Chat

## Read when

Read before changing the Agent page Chat tab, the `/web-chat` routes in
`../../api/domains/web_chat/`, or how a signed-in Member's chat reaches an Agent.

## Role in the system

Web Chat is the Platform built into the dashboard: a Member chats with an Agent from its
Chat tab without connecting a messaging platform. It is a gateway-owned Platform
(`web`, `../../api/domains/communications/plugins/web.py`): a sent message becomes a
durable inbound Delivery that the Agent's runtime adapter claims, and the reply is stored
as an `agent_chat_message` row the dashboard reads directly. Runtime delivery, claims and
cancellation are described in
[runtime and deployment](../architecture/runtime-and-deployment.md); delivery state history
is in the [Communications change log](communications/CHANGELOG.md). Bots support Web Chat
([Agent Bots](agent-bots.md)).

## Conversations are per Member

- Each Member has their own chats with an Agent. A chat is a thread: the `channel_id` of
  every message is the Member's user id, and `thread_id` is `main` for the default chat or
  an id the browser creates for a new chat (up to 128 characters).
- The Chat tab shows only the caller's own chats, and the Conversations tab's channel list
  leaves Web Chat out. The Conversations channel-messages route does not refuse the Web
  Chat Connection, though: anyone with `activity.read` on the Agent who names that
  Connection and a Member's user id reads that Member's chats. A Member can share a chat
  as a [Shared Transcript](shared-transcripts.md).
- `web_chat_thread` holds only what messages cannot: a chat's custom name and when it was
  archived. A chat otherwise exists through its messages.
- A chat's title is its custom name, else its generated title, else its first message from
  the Member (whitespace collapsed, cut at 48 characters), else "Main chat" for `main`.
- The [Agent Barn MCP Endpoint](inbound-mcp.md) chat tools read and write the same
  per-Member chats, so a chat started from an AI app shows in the Chat tab. `send_message`
  returns only the replies to the message it sent: each runtime reply's delivery records the
  inbound delivery it answers as `source_delivery_id`.

## Generated titles

A chat whose first message is sent through Web Chat is marked for a generated title; chats
that already had messages when titles were introduced keep their first-message title.
Only sending a message or restoring a chat (both `agent.update`) asks for a title, and a
failed request never fails the send or restore; reading
the chat list never does. When a marked chat has no custom name, no title and no request
yet, the API records the request and queues a job for the worker 10 seconds later
(`../../api/domains/web_chat/titles.py`). Once the chat has a reply from the Agent, the
worker asks the Agent's model, on the Agent's own model key so the call is billed to the
Agent, for a title of at most six words from the chat's first message and first reply,
keeps its first line (at most 80 characters), stores it and wakes the chat list stream.
While there is no reply and a turn in the chat is still pending or running, the job
checks again after 10, 20, 40 and 80 seconds, then every 2 minutes, for up to 15 minutes
in all. When the turn ends without a reply, the wait runs out, or
the chat is archived, the job drops the request, so the next send, or restoring the
chat, asks again. A failed model call is not retried: the chat keeps its first-message
title. A custom name always wins, including one set before the title arrives.

## The Web Chat Connection

One `web` Communication Connection per Agent carries every Member's chats. Sending a
message or renaming a chat creates it when it is missing. Reading, streaming, stopping
and archiving never create it: on an Agent nobody has chatted with they return an empty
result or `204`.

## Routes and permissions

All routes are under `/organizations/{organization_id}/agents/{agent_id}/web-chat` and
follow the [RBAC brief](rbac/IMPLEMENTATION-BRIEF.md): reads need `activity.read`, changes
need `agent.update`, and every route acts only on the caller's own chats.

| Route | Permission | Behaviour |
|---|---|---|
| `GET threads` | `activity.read` | The caller's chats with messages, most recent first, archived ones left out. `limit` 1–100 (default 100). `before_message_id` continues after the chat whose `last_message_id` it is. With `archived=true`, the caller's archived chats instead, most recently archived first and including ones with no messages; `before_thread_id` continues after that archived chat. Each cursor with the other list is `422`. Each chat carries `archived`. |
| `GET threads/stream` | `activity.read` | Server-sent events: the caller's newest 100 chats as one JSON array on connect, then the whole array again whenever a wakeup for the Agent changes it, with keep-alive comments while idle. Messages, generated titles, renames, archiving and restoring each send a wakeup; generated titles, renames, archiving and restoring send the array even when the newest 100 chats are unchanged. |
| `GET threads/{thread_id}/details` | `activity.read` | One of the caller's chats, archived or not, shaped like a `GET threads` row. A chat id the caller has never used reads as an empty, unarchived chat with its default title, and the route never creates the Web Chat Connection. |
| `PATCH threads/{thread_id}` | `agent.update` | Sets the chat's custom name. Works before the chat's first message. |
| `DELETE threads/{thread_id}` | `agent.update` | Archives the chat: hidden from the list, messages kept. Restoring it or sending to it again brings it back. |
| `POST threads/{thread_id}/restore` | `agent.update` | Brings an archived chat back to the list; `204` whether or not it was archived. |
| `GET messages` | `activity.read` | One chat's messages in time order. Without a cursor, the newest `limit` (1–500, default 500). `before_id` returns the `limit` messages just before that message; `after_id` returns the messages after it. Giving both is `422`. |
| `POST messages` | `agent.update` | Sends `text` (up to 20,000 characters) and up to 10 `attachment_ids` to `thread_id`; `202` with the stored message. Needs text or a file; `text` may be empty when files are attached. Refused when the Organization's [Tier](tiers.md) leaves out Web Chat, unless `approval_id` answers a command approval the Agent asked for; an approval answer carries no files. |
| `POST threads/{thread_id}/stop` | `agent.update` | Cancels the chat's active turn and stops the runtime's work on it ([cancellation](../architecture/runtime-and-deployment.md)); on OpenClaw a command the turn already started still runs to its end. `204` whether or not one was active. |
| `GET stream` | `activity.read` | Server-sent events for one chat. It opens with a comment at once, so the stream reads as connected before any message or wakeup (the API's compression middleware holds response headers until the first chunk). Then, without `from_id`, the newest 500 messages; with `from_id`, that message and every later one. Then each new or changed message as it is committed, with keep-alive comments while idle. |

Each message carries its Delivery's status, `cancel_requested_at`, a safe `error_message`
when the turn failed, and the `approval` an approval prompt asks for
([interactive approvals](interactive-approvals/CHANGELOG.md)). While a Hermes Agent
works on a turn, the Member's message carries the answer it is writing as `live_text`,
updated at most twice a second, and the step it is on as `live_status`: the text it wrote
before its latest tool call, else that tool call's progress line. An OpenClaw Agent sends
only `live_status`, the progress line of the latest tool it started, and then the whole
reply. Both are `null` once the reply arrives or the turn ends
([live updates](../architecture/runtime-and-deployment.md)). An Agent acting for the
Member it chats with is covered in [Chat grants](chat-grants.md).

When a model call fails during a turn, the Agent's in-pod model proxy records why, the
same way it records a spent limit ([costs](costs.md)), and the failed turn's
`error_message` says so in plain words: `MODEL_KEY_REJECTED` when the model service
answers `401`, `MODEL_CREDIT_EXHAUSTED` for `402`, `MODEL_ACCESS_DENIED` for `403`,
`MODEL_NOT_FOUND` for `404`, `MODEL_BUSY` for `429`, and `MODEL_UNAVAILABLE` for a `408`, a
`5xx`, or when the service cannot be reached. The proxy retries the last two itself before
it gives up, and only those two make the turn retryable. Only
failed chat completions are recorded, and the record is read only when the turn has
already failed, so a call that failed and then succeeded on retry inside a successful
turn changes nothing. The record holds the latest failure for each model key, and the
runtimes give the proxy no way to tell which turn made the call. So it is used only for
a turn during which no other Web Chat or email turn of the Agent ran; a turn that
overlapped another keeps its own reply or error, and that error is classified as any
other failure. A turn that ends with a notice the proxy gave as a reply fails with that
notice's code, overlapped or not
([model proxy notices](../architecture/runtime-and-deployment.md#model-proxy-notices)). Email turns get the same codes, and native chat channels post the same words as a reply.

### When the Agent stops

A Web Chat message is never answered again by itself after its Agent stopped. It ends as
failed, and the chat says why under it:

| Code | When |
|---|---|
| `AGENT_INTERRUPTED` | The Agent was working on the message when its runtime stopped |
| `AGENT_DOWN` | The message was still waiting and the Agent isn't coming back |
| `EMPTY_REPLY` | The turn ended without a reply, for any other reason |

- **After a restart** the new runtime adapter reports the messages the last one left in
  progress, ones waiting for an approval included, before it takes a new one
  ([protocol](../architecture/runtime-and-deployment.md#runtime-neutral-communications)). A
  message whose claim expired ends the same way.
- **When the Agent doesn't come back**, the [`agent-health-check`](agents.md#crash-emails)
  job ends messages that have waited 3 minutes or longer. It does so when the Agent has not
  been `RUNNING` for 3 minutes, has crashed and not been ready for 3 minutes, or has not been
  ready for 10. A restart stops and starts the Agent in two requests, so a stop only counts
  after those 3 minutes. An Agent being started, stopped, updated, moved or restored is left
  alone, and the job looks at the Agent again before it ends anything.
- **OpenClaw** resumes an interrupted turn itself after a restart. The `agentbarn-notices`
  plugin ends that resumed run in `connection:` sessions only, so Slack, Discord and
  Telegram keep resuming.
- **Hermes** reports an interrupted run as completed, with the text written so far. Its
  `agentbarn-notices` plugin records the interruption, so that text is not sent as the answer.
  Only losing the runtime's event stream counts as an interruption. When the adapter can't
  reach Agent Barn with a finished answer, it sends that answer again, with the same key,
  until the claim it held would have run out, rather than running the turn again. After that
  the claim expires.
- **Email** is retried as before. Stopping a turn still shows it as stopped.

## Attached files

A message's files are the Agent's own [files](agent-artifacts.md), uploaded first through
`agents/{agent_id}/artifacts`. Sending checks each id is a `READY` file of this Agent
(`404` when it is missing or another Agent's, `409` when it is not ready) and lists it once;
the same file twice is `422`. The Delivery stores each file's id, name, type and size, and
the Agent's prompt gets the message text followed by one line per file with that id and
the `agentbarn-artifacts retrieve <id> <path>` command to fetch it. Images reach the
Agent as files, not as vision input.

Each message lists its `attachments` with `available`: whether the file is still `READY`
for the Agent, read when the message is read. Files follow the normal
[retention](agent-artifacts.md), so `available` turns false once a file expires or is
deleted. A chat whose first message has only files is titled like one with no messages.

## Dashboard

The Chat tab loads a chat's newest 100 messages and offers "Load earlier messages" while a
full page came back; the chat list loads 100 chats at a time with "Show more"
(`../../web/src/features/agents/hooks/use-web-chat.ts`, `use-web-chat-threads.ts`).

The composer's paperclip shows only while the Agent's file storage is ready. Each chosen
file uploads at once and shows as a chip; removing a chip deletes the uploaded file, and a
message takes at most 10. Send waits for uploads still running: a chip removed meanwhile is
left out of the message, and when one of them fails, the others stay attached, so removing
the failed one and sending again sends the rest. A sent file shows under its message as a chip that downloads it,
or as "Unavailable" once it is no longer available
(`../../web/src/features/agents/components/web-chat-attachments.tsx`).

Send's handling of running uploads depends on the assistant-ui version, which is held at
`@assistant-ui/react` 0.15.17 and `@assistant-ui/react-markdown` 0.14.13, with
`@assistant-ui/core`, `@assistant-ui/store`, `@assistant-ui/tap`, `assistant-stream` and
`assistant-cloud` pinned in `../../web/package.json` `overrides`. In 0.15.45, Send clears the
composer at once and sends the files once their uploads finish, so a file still uploading can
no longer be removed after Send. The test "a file removed while its upload holds up Send is
left out of the message" (`../../web/tests/e2e/agent-detail-page.spec.ts`) fails there. Files
are no longer dropped in 0.15.45 when Send is pressed mid-upload, the reason the hold was
first given. An upgrade either adopts the new behavior, changing that test and the paragraph
above, or keeps Send from starting while an upload runs.

An Agent's link to its own connection page (`/connect/{organization}/{agent}`) shows under
its message as a card, in place of the bare link, whose **Add key** or **Replace key** opens the
connection form in a dialog over the chat; see
[Connecting from chat](integrations.md#connecting-from-chat).

The Chat tab does not show the Agent page's "Messaging setup" card, which every other
section shows while the Agent has no Connection besides Web Chat.

While the open chat's turn has `live_text`, the tab shows it as the Agent's reply at the
end of the chat; the stored reply replaces it. While it has `live_status` and no
`live_text`, the working line shows that status instead of "is working".

Each time the chat's stream connects or reconnects, the tab passes `from_id`: the newest
message it has had from the history or the stream, or its earliest loaded message still
`PENDING` or `PROCESSING` when that one is older, so the replay holds only messages it
already shows or that came after them. A message the tab has only from its own send does
not count, because messages sent from elsewhere while the stream was down can be older;
with no other message loaded, the tab passes no `from_id`. The tab keeps this with the chat's
loaded messages, so it holds after leaving Chat and coming back, and a message the stream
brings that is older than ones already shown is placed in time order. "Load earlier messages" adds the
older page to what the tab shows at that moment, so messages the stream delivered while it
loaded stay. The chat list
follows `GET threads/stream` while the Chat tab is open; when more than one page of chats
is loaded, a changed list reloads the loaded pages instead. Each array it receives also
reloads the archived chats and whether the open chat is archived.

When a chat's title changes while the chat list is shown (its first message arrives, its
generated title is stored, or it is renamed), the new title types in a character at a time;
with reduced motion it switches at once
(`../../web/src/features/agents/hooks/use-typed-text.ts`).

When the viewer has sent at least two of the open chat's loaded messages and the pane has
room beside the message column, a rail at the chat's left edge has one tick per message
they sent. Hovering or focusing a tick shows the start of that message, or its file names
when it has no text; choosing it scrolls the message to the top of the chat and marks that tick current until
the viewer scrolls; otherwise the tick for the message in view is current. The arrow keys, Home and End move between
ticks. Only loaded messages get ticks; "Load earlier messages" adds the earlier ones
(`../../web/src/features/agents/components/web-chat-prompt-navigator.tsx`).

Below the desktop layout the Chat tab is a framed panel with its own chat list beside the
chat. On a phone-width screen (under 640px) the list moves into a sheet opened from the
"Chats" button in the chat's header, which closes once a chat is opened or started; the
header drops the Agent's avatar and subtitle, and the live-updates and Share labels show
as their dot and icon. Each chat's options button stays visible on touch screens. Below
the desktop layout the section menu in the top bar also lists the chats above the
Agent's sections while Chat is open, and closes the same way.

The Archived section at the bottom of the chat list loads archived chats 100 at a time
when opened, each with a Restore button. Choosing an archived chat opens it read-only: a
"Restore chat" bar replaces sending and answering approvals until it is restored.
Archiving the open chat opens the next chat in the list, else a new one.

Main chat (`main`) is listed even before its first message, and the tab opens on it when
the URL names no chat, unless it is archived; then the tab opens on the most recent chat,
else a new one. The tab reads whether Main and the open chat are archived from
`GET threads/{thread_id}/details`, so a chat opened by its URL is read-only however long ago it
was archived. Sending and answering approvals wait until that read says the chat is not
archived; while it is loading or has failed, the chat is read-only. A chat-list update that
lists the open chat confirms it is not archived; one that leaves it out reads it again, and
the chat is read-only until that read succeeds. Opening a chat, including coming back to Chat,
always reads it again, with the same rule.
