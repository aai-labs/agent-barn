# Shared Transcripts

## Read when

Read before changing how Conversation Messages are shared publicly: the snapshot, Share Links, the public `/s/{token}` page, its safety headers, or who may share and revoke. Terms are in [`CONTEXT.md`](../../CONTEXT.md) (**Shared Transcript**, **Share Link**); the decision to snapshot and to serve on the dashboard origin is in [the ADR](../adr/2026-12-03-shared-transcripts-are-snapshots-on-the-dashboard-origin.md). Delivery state is in [the epic log](shared-transcripts/CHANGELOG.md).

## Role in the system

A Shared Transcript is a frozen, public copy of one Agent's Conversation Messages from one place. Anyone holding its Share Link reads it at `/s/{token}` on the dashboard's own origin without signing in. A Web Chat thread can be shared, and so can a channel, direct message or thread from the Conversations tab, in each case a chosen range of it. A Platform Administrator can take any Share Link down from its URL.

Sharing is always on: there is no deployment flag and no Organization switch. Organization suspension should hide Share Links while it lasts, but suspension is not implemented yet (see the epic log).

## Invariants

- **Snapshot.** Sharing copies each message's text into `shared_transcript_message`. Later edits, deletions or new messages in the source never change it. Only messages are copied: no Tool Calls, no Web Chat approval parts, and no empty messages.
- **Chosen from a preview.** The sharer previews the latest 1,000 non-empty messages of the source, labelled as they would appear publicly, and picks a consecutive range (`first_message_id` to `last_message_id`, the whole preview when absent) minus `excluded_message_ids`. Exclusions must be inside the range, at least one message must remain, and a message id no longer in the preview is refused.
- **At most 500 messages in a row.** The range may span at most 500 messages, counting excluded ones; a longer range is refused with 400 and a message naming the limit.
- **Anonymized senders.** The Agent's messages carry the Agent's name. Every other sender is "User N", numbered by first appearance; sender ids and names are never copied. A Web Chat thread is the sharer's own, so every message not from the Agent is theirs: "User 1", or their profile's full name when they choose `show_own_name` (refused with 400 when the profile has no name; the email is never used). A Conversations source is always anonymized: every person is numbered across the shared range, `show_own_name` is refused with 400, and the channel's name is never copied.
- **Threads.** A Conversations share numbers its threads from 1 (`shared_transcript_message.thread`, returned by the public read). A thread counts only while the share holds two or more of its messages; a message outside a thread, or left alone in one by the range, has none. Web Chat shares have none.
- **Mentions.** In a Conversations share, Slack (`<@U…>`, `<@U…|name>`) and Discord (`<@123>`) mentions become "@someone", or "@{Agent}" for the Agent's own (`mentions.py`). The Agent's platform id isn't stored for runtime-owned Connections, so it is inferred as the id that opens people's messages but never sends one. The preview shows the rewritten text. Names typed as plain text are copied as written.
- **Conversations sources.** A source names a Connection of the Agent (a retired one too, not Web Chat) and a channel id; a channel or direct message share holds every thread, each root followed by its replies, in the order the Conversations tab shows them, and a thread share (`thread_root_id`, the root message's id) holds the root and its replies. The Shared Transcript's Platform is the Connection's. Names or mentions written inside message text are copied as written; the dialog warns the sharer to leave such messages out.
- **Only the title changes.** The sharer can rename a live Shared Transcript (`PATCH`); its messages never change. Renaming records no audit event.
- **What the public read returns:** title, the Agent's name (a snapshot taken at share time), the source Platform, the share date and the messages. Never the Organization, the channel, sender identities, the sharer or message times.
- **Owned by the Organization.** `shared_transcript.organization_id` and `agent_id` scope every authenticated query. The sharer is provenance (`shared_by_user_id`, `shared_by_display`) with no foreign key, so the record survives the sharer leaving.
- **The token is stored only as its SHA-256**, like a Personal API Key, and is shown once when created. Access logs redact it.
- **Not found is uniform.** An unknown, malformed or revoked token, and a deleted Agent's link all answer the same 404.
- **Revoking is permanent** and recorded once; revoking again is a no-op 204. A takedown is a revocation, so it is permanent too and the Organization's list shows the share as revoked.

## Authorization

- **Share a Web Chat thread** (`POST /organizations/{org}/agents/{agent_id}/shared-transcripts`): `agent.update` through `AgentAuthorization.require_action` (concealed Agent 404, visible without the grant 403). Only the requester's own thread can be shared: the channel is always the caller's user id, so no request value can name another person's thread.
- **Preview** (`GET /organizations/{org}/agents/{agent_id}/shared-transcripts/preview?thread_id=`): the same check and the same own-thread rule as sharing.
- **Share from Conversations** (the same `POST` with `source.kind = "CONVERSATION"`) and its **preview** (`GET …/shared-transcripts/conversation-preview?connection_id=&channel_id=&thread_root_id=`): the Agent Permission `agent.conversation.share`, held only by the locked Agent Owner role, so Agent Owners and, through implicit Agent Owner authority, Organization Owners and Admins. A concealed Agent is 404, a visible one without it 403. An unknown Connection, channel or thread root is 404. The preview shows the sharer each person's name beside their number; only the numbers are published. Each preview message carries `thread_root_id` when it is in a thread with replies, so the dialog draws the same thread bars as the page, numbered the same way ("Thread 02 · 5 messages", "shared as a single message" or "left out" as messages are left out). Direct messages are allowed; the dialog warns that someone wrote privately.
- **List** (`GET /organizations/{org}/shared-transcripts?page=&page_size=`): newest first with view counts and a status (`LIVE`, `REVOKED`, `AGENT_DELETED`). Holders of the Organization Permission `shared_transcript.manage` (Owners and Admins only; no Agent Access Role carries it) see every share with its sharer's display; anyone else sees only their own. Links are never listed: only their hash is stored.
- **Rename** (`PATCH /organizations/{org}/shared-transcripts/{id}`) and **Revoke** (`DELETE …`): the sharer, or a holder of `shared_transcript.manage`. Anyone else, or another Organization, gets 404. Renaming a revoked share is 404; revoking it again is a no-op 204. The sharer can still act after losing access to the Agent. The audit event's actor is whoever revoked.
- **Take down** (`POST /platform/shared-transcripts/takedowns` with `{"link"}`): Platform Administrators only (403 for anyone else, Organization Owners included). The link may be the page URL, its `/download` URL, the `/s/{token}` path or the bare token; anything else is 400. The token's hash finds the share in any Organization; an unknown one is 404. One already revoked, by anyone, answers 200 with `already_revoked: true` and records nothing. The answer is only the title, the Agent's name, the Organization's name and `already_revoked`: there is no list or search, so a Platform Administrator can't browse Shared Transcripts. Platform Settings → Shared chats has the paste-and-confirm form.
- **Read** (`GET /public/shared-transcripts/{token}`): no authentication. It is not background work and not an Agent surface: the token is the whole capability, and it resolves exactly one live Shared Transcript.
- Sharing is available on every Tier; it is not a Tier Entitlement.

## Public page

`/s/{token}` is a Route Handler (`ui/src/app/s/[token]/route.ts`) that returns one standalone HTML document, modelled on pi's session export (one file, styles inline) but rendered on the server with no script. The web app's server fetches the public read with no cookie or token, so the page never depends on dashboard credentials and no dashboard code or provider loads. `/s/{token}/download` returns the same document with `Content-Disposition: attachment`; a downloaded copy uses absolute links and has no download link. Both count a view.

- **Markdown** renders with `react-markdown`, GFM and `rehype-highlight` (highlight.js classes, guessed when a block names no language) in `transcript-markdown.tsx`. Raw HTML becomes visible text and is never parsed. Images become their alt text, so nothing loads from another origin. Links keep only absolute `http`, `https` and `mailto` targets, with `rel="nofollow noopener noreferrer"`; anything else renders as plain text.
- **Headers** (`transcriptHeaders`): `Content-Security-Policy: default-src 'none'; style-src 'sha256-…'` (the inline stylesheet's hash), `font-src 'self'` (`data:` in a download), `img-src 'none'`, `base-uri 'none'`, `form-action 'none'`, `frame-ancestors 'none'`. No `script-src`, so nothing runs. The same policy minus `frame-ancestors` is repeated in a meta tag so a saved copy keeps it. Also `X-Robots-Tag: noindex, nofollow` (and a robots meta tag), `Referrer-Policy: no-referrer` so the token never leaves in a Referer, `Cache-Control: private, no-store`.
- **Unfurl card**: Open Graph and Twitter tags carry the title, the Agent's name and the generic image at `/s/card`, never message text. Absolute URLs use the forwarded Host of the request.
- **Not found and busy** render the same small document: 404 for every unknown, revoked or hidden link; 429 with the API's `Retry-After` when the read is rate-limited.
- **Look** follows agentbarn.dev: General Sans and IBM Plex Mono, square corners, the title with "with {Agent}" in orange, and a bordered panel with an orange offset shadow. Each message is one compact row: its number, the sender (the Agent's in orange, tagged "Agent") and the text. A thread sits under a "Thread 03 · 8 messages" bar with no rules between its messages, which alternate a slightly darker background (`--stripe`); the bar is a `<details>` summary, so threads fold away with no script. Phones stack the sender above the text. The barn mark is an inline SVG because the policy loads no images. The fonts are self-hosted in `ui/public/fonts/share/` (the same files agentbarn.dev serves). The page loads them from its own origin (`font-src 'self'`); a downloaded copy embeds them as data URIs (about 140 KB, `font-src data:` with its own stylesheet hash), so it reads the same offline. If the files can't be read, the download falls back to system fonts and the server logs an error.
- **Sign-up**: every page ends with the "Run your AI agents from one place." band. Its "Get started" goes to the installation's `/signup` while self-signup is enabled, and to https://agentbarn.dev otherwise; the header shows "Get started" only while self-signup is enabled. The barn mark goes to agentbarn.dev, not into the installation. There is no footer: the band says what Agent Barn is.
- Light and dark follow `prefers-color-scheme`. The stylesheet is a constant (`transcript-styles.ts`) because its hash is in the policy.

## Rate limiting and views

The public read is limited per API process: 100 reads at once then 20 per second in total, and 30 at once then 1 per second per link, answering 429 with `Retry-After`. It cannot be per visitor: the API sees the web app's server, and the shared cluster's ingress hides client addresses (see [trial onboarding](trial-onboarding.md)). Each successful read adds one to `view_count`; nothing about the viewer is stored. Unfurl bots count as views.

## Audit

`shared_transcript.created`, `shared_transcript.revoked` and `shared_transcript.taken_down` are Organization-scoped Domain Events handled only by `security_audit.projection`, so the Organization's Owners and Admins see a takedown in their audit log. The Subject is the Agent; the payload holds the Organization, Agent and Shared Transcript ids, the title, the message count and display snapshots, never message text. A takedown's actor is the Platform Administrator as a User with no Organization, displayed by email, as for other Platform Administrator actions on an Organization.

## Source map

| Concern | Source |
| --- | --- |
| Tables, DTOs, limits | `../../api/domains/shared_transcripts/models.py`, migration `b3f1c7a2d940` |
| Snapshot, labels, authorization, public read | `../../api/domains/shared_transcripts/service.py` |
| Queries, view count, staged events | `../../api/domains/shared_transcripts/repository.py` |
| Public read limits | `../../api/domains/shared_transcripts/rate_limit.py` |
| Routes, access-log redaction | `../../api/domains/shared_transcripts/routes.py` |
| Share dialog (preview, selection, rename), the Share chat button, the Conversations share buttons, Settings → Shared chats, Platform Settings → Shared chats (takedown) | `../../ui/src/features/shared-transcripts/`, `../../ui/src/features/agents/components/chat-tab.tsx`, `conversations-tab.tsx`, `../../ui/src/app/dashboard/[orgId]/settings/page.tsx`, `../../ui/src/features/platform-settings/components/platform-settings.tsx` |
| Public page, download, headers, markdown | `../../ui/src/app/s/`, `../../ui/src/features/shared-transcripts/transcript-*.ts(x)`, `share-link-response.ts` |
| Tests | `../../api/tests/integration/test_shared_transcripts.py`, `test_shared_transcripts_conversations.py`, `test_shared_transcripts_takedown.py`, `test_shared_transcripts_schema.py`, `../../api/tests/unit/test_shared_transcript_snapshot.py`, `../../ui/tests/e2e/shared-transcript-*.spec.ts`, `platform-shared-transcript-takedown.spec.ts` (fixtures served by `ui/tests/support/stub-backend.mjs`) |
