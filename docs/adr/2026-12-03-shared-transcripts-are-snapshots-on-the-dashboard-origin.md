# Shared Transcripts are snapshots served on the dashboard origin

Status: Accepted
Date: 2026-12-03

A Shared Transcript copies the selected Conversation Messages at the moment of sharing instead of showing the source live. A live view would make every later message in the location public without anyone choosing it, and would let source deletions or edits silently change a page people already link to. To include newer messages, a person shares again.

Share Links are served from the dashboard's own origin, not a separate one, because Agent Barn has no separate public subdomain and adding one would put another hostname on every Installation, self-hosted ones included.

## Consequences

- Copying the messages doubles their storage for every share. That is why a single Shared Transcript is capped (500 messages).
- Message content is untrusted text from outside the Organization and now renders on the same origin as authenticated dashboard sessions. The public page must sanitize markdown, never render raw HTML or load remote images, and send its own restrictive Content Security Policy. It must not depend on, or be able to read, dashboard credentials.

## Revisit when

- Agent Barn gains a separate public origin. Move Share Links there.
- People repeatedly re-share the same location to keep it current. Consider a separate, explicitly live share kind; don't make snapshots live.
