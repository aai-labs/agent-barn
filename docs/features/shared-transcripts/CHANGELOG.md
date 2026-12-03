# Shared Transcripts — change log

Status: Active
Epic: no ticket yet
Related context: [Shared Transcripts](../shared-transcripts.md), [ADR](../../adr/2026-12-03-shared-transcripts-are-snapshots-on-the-dashboard-origin.md), [`CONTEXT.md`](../../../CONTEXT.md), [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md)

## Current state

- Delivered: slice 1 behind `SHARED_TRANSCRIPTS_ENABLED` (off by default). A whole Web Chat thread can be shared and read at `/s/{token}`; the sharer can revoke.
- The public page is a standalone, script-free HTML document with server-rendered markdown and syntax highlighting, downloadable as a file.
- Delivered: slice 2. The sharer previews the thread, picks a range minus exclusions (at most 500 in a row), may show their own name, and can rename the share after creating it.
- Next: slice 3 (Organization controls, then turn on or remove the flag).
- Blockers: slice 3 depends on Organization suspension, which `CONTEXT.md` defines but the code does not implement.

## Changes

### 2026-12-03 — slice 2: preview before sharing

- Delivered: `GET …/agents/{agent_id}/shared-transcripts/preview` (the latest 1,000 non-empty messages of the requester's own thread, labelled as shared, with `own_name`); `first_message_id`, `last_message_id`, `excluded_message_ids` and `show_own_name` on create; `PATCH …/shared-transcripts/{id}` to rename (sharer only, not revoked). The Share dialog lists the messages with checkboxes (shift-click selects a run), a title field defaulting to the first selected message, and "Show my name"; after creating, the title can be edited.
- Changed: the chat header button reads "Share chat", since the page already has a "Share" button for Agent access. The 500 cap now counts the chosen range after empty messages are dropped, not the raw thread. `snapshot_messages` takes one `sharer_label` for Web Chat instead of matching a sender id, because every non-Agent message in a Web Chat thread is the sharer's.
- Evidence: 9 more API integration tests (preview labels and empties, range with exclusion and own name, no name refused, a 500 range from 600 messages and a 501 range refused, the 1,000 reach, another person's message id refused, preview permissions, rename and its refusals; 28 in all) and unit tests for the selection rules. 3 Playwright tests for the dialog against mocked routes check the exact request body (range, exclusion, own name), shift-click, the rename request and the disabled name option; screenshots of both dialog steps checked. Not run against a live API this slice: the API tests and the Playwright request-body assertion cover the two sides of the contract.
- Follow-up: renaming has no audit event; a Settings list of shares (slice 3) is the only way to rename after closing the dialog.

### 2026-12-03 — slice 1: standalone HTML page and download

- Delivered: `/s/{token}` is now one standalone HTML document (styles inline, no script), modelled on pi's session export but rendered on the server; markdown with GFM and highlighted code; `/s/{token}/download` saves the same document. The generic unfurl image moved to `/s/card`.
- Changed: added `react-markdown` and `rehype-highlight` to the UI (approved). The Next page, its `proxy.ts` nonce CSP and the `/s` entry in `PUBLIC_PATHS` are gone: the policy is now `default-src 'none'` with the stylesheet's hash and no `script-src`, set by the Route Handler.
- Evidence: 7 Playwright tests against the stub backend (dev server and production build): hostile HTML, script, iframe and images shown as text with no `script`/`img`/`iframe` element and no off-origin request; `javascript:` and relative links dropped; safe links carry the `rel`; highlighted Python, a table and a task list; unfurl tags without message text; the download's filename, CSP meta tag and absolute links; uniform 404; 429 with `Retry-After`; the card is a PNG. Screenshots checked in light, dark and at phone width (no horizontal scroll).

### 2026-12-03 — slice 1: share a whole Web Chat thread

- Delivered: `POST /organizations/{org}/agents/{agent_id}/shared-transcripts` (`agent.update`, own thread only, 500-message cap), `DELETE /organizations/{org}/shared-transcripts/{id}` (sharer only), `GET /public/shared-transcripts/{token}` (unauthenticated, rate-limited, counts views), `GET /organizations/{org}/shared-transcripts/availability`.
- Changed: schema (`shared_transcript`, `shared_transcript_message`, migration `b3f1c7a2d940`); Domain Events `shared_transcript.created` and `.revoked` for the security audit; config flag and Helm value; UI Share button and dialog in Web Chat; public page with its own CSP, noindex, unfurl card and footer.
- Evidence: 19 API integration tests (permissions, other Organizations, snapshot immutability, identical not-found, audit payloads, cap, rate limit, flag), schema-matches-models and migration downgrade tests, unit tests for labels and the limiter. The page was loaded logged out in the running app: it rendered with no API call from the browser, no `img` or `iframe`, script and HTML shown as text, the CSP and noindex headers present; after revoking, the same URL showed the not-found page.
- Follow-up: the decisions in "In transition" and "Blockers".
