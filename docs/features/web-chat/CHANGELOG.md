# Web Chat refresh — change log

Status: Active
Epic: Web Chat refresh (no ticket yet)
Related context: [Web Chat](../web-chat.md), [runtime and deployment](../../architecture/runtime-and-deployment.md), [Communications change log](../communications/CHANGELOG.md)

## Current state

- Delivered: older messages and chats load page by page; stopping or archiving no longer sets up Web Chat on an Agent nobody has chatted with; the chat stream resumes from what the tab already shows; the chat list updates without a reload; archived chats are listed and can be restored.
- In transition: nothing.
- Next: Stop that halts the runtime; live answer text and progress on Hermes; attachments; search; generated titles; feedback.
- Blockers: none.

## Changes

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
