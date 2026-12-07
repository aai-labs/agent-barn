# Web Chat refresh — change log

Status: Active
Epic: Web Chat refresh (no ticket yet)
Related context: [Web Chat](../web-chat.md), [runtime and deployment](../../architecture/runtime-and-deployment.md), [Communications change log](../communications/CHANGELOG.md)

## Current state

- Delivered: older messages and chats load page by page; stopping or archiving no longer sets up Web Chat on an Agent nobody has chatted with.
- In transition: nothing.
- Next: stream resume and a live chat list; then archive list and restore; Stop that halts the runtime; live answer text and progress on Hermes; attachments; search; generated titles; feedback.
- Blockers: none.

## Changes

### 2026-12-07 — Older history and Connection fix

- Delivered: `GET .../web-chat/messages` takes `limit` (1–500) and `before_id`; `before_id` with `after_id` is `422`. `GET .../web-chat/threads` takes `limit` (1–100) and `before_message_id`, and each chat carries `last_message_id`. The Chat tab loads 100 messages and 100 chats at a time with "Load earlier messages" and "Show more".
- Changed: Stop and archive return `204` without creating the Web Chat Connection when it does not exist; rename still creates it. The unused `WebChatMessageAccepted` model is removed. [Web Chat](../web-chat.md) is the feature document.
- Follow-up: stream resume and the live chat list.
