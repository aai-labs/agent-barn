# Shared Transcripts — change log

Status: Active
Epic: no ticket yet
Related context: [Shared Transcripts](../shared-transcripts.md), [ADR](../../adr/2026-12-03-shared-transcripts-are-snapshots-on-the-dashboard-origin.md), [`CONTEXT.md`](../../../CONTEXT.md), [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md)

## Current state

- Delivered: slice 1 behind `SHARED_TRANSCRIPTS_ENABLED` (off by default). A whole Web Chat thread can be shared and read at `/s/{token}`; the sharer can revoke.
- In transition: message bodies on the public page render as plain text, not markdown, until rendering markdown is approved (it needs `react-markdown` as a direct UI dependency). No Playwright coverage yet.
- Next: markdown rendering and its sanitizer tests, then slice 2 (preview: range, exclusions, title, show own name).
- Blockers: approval to add `react-markdown`. Slice 3 depends on Organization suspension, which `CONTEXT.md` defines but the code does not implement.

## Changes

### 2026-12-03 — slice 1: share a whole Web Chat thread

- Delivered: `POST /organizations/{org}/agents/{agent_id}/shared-transcripts` (`agent.update`, own thread only, 500-message cap), `DELETE /organizations/{org}/shared-transcripts/{id}` (sharer only), `GET /public/shared-transcripts/{token}` (unauthenticated, rate-limited, counts views), `GET /organizations/{org}/shared-transcripts/availability`.
- Changed: schema (`shared_transcript`, `shared_transcript_message`, migration `b3f1c7a2d940`); Domain Events `shared_transcript.created` and `.revoked` for the security audit; config flag and Helm value; UI Share button and dialog in Web Chat; public page with its own CSP, noindex, unfurl card and footer.
- Evidence: 19 API integration tests (permissions, other Organizations, snapshot immutability, identical not-found, audit payloads, cap, rate limit, flag), schema-matches-models and migration downgrade tests, unit tests for labels and the limiter. The page was loaded logged out in the running app: it rendered with no API call from the browser, no `img` or `iframe`, script and HTML shown as text, the CSP and noindex headers present; after revoking, the same URL showed the not-found page.
- Follow-up: the decisions in "In transition" and "Blockers".
