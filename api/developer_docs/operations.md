# Conversations, communications, and operations

The product API exposes more than Agent lifecycle calls. Use the [operation catalog](/api/v1/discovery) or [OpenAPI](/api/v1/openapi.json) for every method and request schema on this deployment.

- Activity summaries and feeds are under `/organizations/{organization_id}/activity`.
- Agent conversation history, tool calls, log snapshots, and the log stream are under `/organizations/{organization_id}/agents/{agent_id}/...`. Web Chat endpoints let an authorized user inspect and send messages to a visible Agent. Web Chat messages and chats are read newest first in pages: pass `limit` with `before_id` for earlier messages, or with `before_message_id` (a chat's `last_message_id`) for older chats. The Web Chat message stream takes `from_id` to replay from that message on instead of the newest 500, and `web-chat/threads/stream` sends the newest 100 chats on connect and again whenever they change. `web-chat/threads?archived=true` lists archived chats, paged with `before_thread_id`, and `POST web-chat/threads/{thread_id}/restore` brings one back. A Web Chat message can carry up to 10 of the Agent's ready files in `attachment_ids` (uploaded through `agents/{agent_id}/artifacts`), and its `text` may then be empty; each message lists its `attachments`, with `available` false once a file has expired or been deleted.
- Organization Agent Settings are under `/organizations/{organization_id}/agent-settings`; they require Organization permissions.
- Agent Webhooks are managed through the Agent-scoped product routes. Public webhook delivery uses its own ingress authentication, not a Personal API Key.
- Communications Connection routes expose setup and operational controls. Runtime/provider callbacks and the separate Communications gateway retain their protocol-specific credentials.
- Agent restore points are managed through Agent-scoped routes and existing Agent Permissions.
- Shared Transcripts are created and previewed under `/organizations/{organization_id}/agents/{agent_id}/shared-transcripts`, and listed, renamed and revoked under `/organizations/{organization_id}/shared-transcripts`. `GET /public/shared-transcripts/{token}` reads one without authentication: the Share Link token is the whole credential.
- Cost endpoints include Organization summaries and Agent costs. Platform cost and LLM budget routes require current Platform Administrator authority.

A Personal API Key reaches every user-authenticated Product API operation through the shared authentication dependency. A read-only key cannot make write requests. Tenant and Agent Access checks remain the same as for a browser session. Consult each operation's OpenAPI security declaration and response model before calling it.
