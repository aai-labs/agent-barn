# Shared Transcripts

## Read when

Read before changing how Conversation Messages are shared publicly: the snapshot, Share Links, the public `/s/{token}` page, its safety headers, or who may share and revoke. Terms are in [`CONTEXT.md`](../../CONTEXT.md) (**Shared Transcript**, **Share Link**); the decision to snapshot and to serve on the dashboard origin is in [the ADR](../adr/2026-12-03-shared-transcripts-are-snapshots-on-the-dashboard-origin.md). Delivery state is in [the epic log](shared-transcripts/CHANGELOG.md).

## Role in the system

A Shared Transcript is a frozen, public copy of one Agent's Conversation Messages from one place. Anyone holding its Share Link reads it at `/s/{token}` on the dashboard's own origin without signing in. Today only a whole Web Chat thread can be shared; ranges, Conversations sources and Organization controls are later slices.

The feature is behind the deployment flag `SHARED_TRANSCRIPTS_ENABLED` (Helm `sharedTranscriptsEnabled`), off by default. Off means: `GET …/shared-transcripts/availability` answers `available: false` and the UI shows no Share button, creating answers 404, and every Share Link reads as not found.

## Invariants

- **Snapshot.** Sharing copies each message's text into `shared_transcript_message`. Later edits, deletions or new messages in the source never change it. Only messages are copied: no Tool Calls, no Web Chat approval parts, and no empty messages.
- **At most 500 messages.** A source with more is refused with 400 and a message naming the limit.
- **Anonymized senders.** The Agent's messages carry the Agent's name. Every other sender is "Participant N", numbered by first appearance; sender ids and names are never copied. (A Web Chat sharer choosing to show their own name is slice 2.)
- **What the public read returns:** title, the Agent's name (a snapshot taken at share time), the source Platform, the share date and the messages. Never the Organization, the channel, sender identities, the sharer or message times.
- **Owned by the Organization.** `shared_transcript.organization_id` and `agent_id` scope every authenticated query. The sharer is provenance (`shared_by_user_id`, `shared_by_display`) with no foreign key, so the record survives the sharer leaving.
- **The token is stored only as its SHA-256**, like a Personal API Key, and is shown once when created. Access logs redact it.
- **Not found is uniform.** An unknown, malformed or revoked token, a deleted Agent's link, and the flag being off all answer the same 404.
- **Revoking is permanent** and recorded once; revoking again is a no-op 204.

## Authorization

- **Share a Web Chat thread** (`POST /organizations/{org}/agents/{agent_id}/shared-transcripts`): `agent.update` through `AgentAuthorization.require_action` (concealed Agent 404, visible without the grant 403). Only the requester's own thread can be shared: the channel is always the caller's user id, so no request value can name another person's thread.
- **Revoke** (`DELETE /organizations/{org}/shared-transcripts/{id}`): the sharer only, for now (Owners/Admins in slice 3). Anyone else, or another Organization, gets 404. The sharer can revoke after losing access to the Agent.
- **Read** (`GET /public/shared-transcripts/{token}`): no authentication. It is not background work and not an Agent surface: the token is the whole capability, and it resolves exactly one live Shared Transcript.
- Sharing is available on every Tier; it is not a Tier Entitlement.

## Public page

`ui/src/app/s/[token]/page.tsx` is a Server Component. The web app's server fetches the public read with no cookie or token, so the page never depends on dashboard credentials, and `/s` is in `PUBLIC_PATHS` so no authenticated provider mounts. `ui/src/proxy.ts` gives `/s/*` (and only `/s/*`) its own headers:

- a Content Security Policy with a per-request script nonce: `default-src 'none'`, scripts only from `'self'` with the nonce, `img-src 'self' data:`, `connect-src 'self'`, `base-uri 'none'`, `form-action 'none'`, `frame-ancestors 'none'`. Inline style attributes from shared root-layout widgets are blocked, which leaves the page itself unaffected;
- `X-Robots-Tag: noindex, nofollow` (and a robots meta tag), `Referrer-Policy: no-referrer` so the token never leaves in a Referer, `Cache-Control: private, no-store`.

Message text is rendered as text, never as HTML. The unfurl card carries the title, the Agent's name and a generic image (`opengraph-image.tsx`), never message text. The footer reads "Built on Agent Barn"; its sign-up link shows only while the Installation has self-signup enabled.

## Rate limiting and views

The public read is limited per API process: 100 reads at once then 20 per second in total, and 30 at once then 1 per second per link, answering 429 with `Retry-After`. It cannot be per visitor: the API sees the web app's server, and the shared cluster's ingress hides client addresses (see [trial onboarding](trial-onboarding.md)). Each successful read adds one to `view_count`; nothing about the viewer is stored. Unfurl bots count as views.

## Audit

`shared_transcript.created` and `shared_transcript.revoked` are Organization-scoped Domain Events handled only by `security_audit.projection`. The Subject is the Agent; the payload holds the Organization, Agent and Shared Transcript ids, the title, the message count and display snapshots, never message text.

## Source map

| Concern | Source |
| --- | --- |
| Tables, DTOs, limits | `../../api/domains/shared_transcripts/models.py`, migration `b3f1c7a2d940` |
| Snapshot, labels, authorization, public read | `../../api/domains/shared_transcripts/service.py` |
| Queries, view count, staged events | `../../api/domains/shared_transcripts/repository.py` |
| Public read limits | `../../api/domains/shared_transcripts/rate_limit.py` |
| Routes, access-log redaction | `../../api/domains/shared_transcripts/routes.py` |
| Share dialog and button | `../../ui/src/features/shared-transcripts/`, `../../ui/src/features/agents/components/chat-tab.tsx` |
| Public page and its headers | `../../ui/src/app/s/[token]/`, `../../ui/src/proxy.ts` |
| Tests | `../../api/tests/integration/test_shared_transcripts.py`, `test_shared_transcripts_schema.py`, `../../api/tests/unit/test_shared_transcript_snapshot.py` |
