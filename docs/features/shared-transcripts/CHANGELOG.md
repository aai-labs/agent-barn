# Shared Transcripts — change log

Status: Active (all slices delivered on the branch; awaiting review)
Epic: no ticket yet
Related context: [Shared Transcripts](../shared-transcripts.md), [ADR](../../adr/2026-12-03-shared-transcripts-are-snapshots-on-the-dashboard-origin.md), [`CONTEXT.md`](../../../CONTEXT.md), [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md)

## Current state

- Delivered: slice 1. A Web Chat thread can be shared and read at `/s/{token}`; the sharer can revoke. (Its `SHARED_TRANSCRIPTS_ENABLED` flag was removed in slice 3.)
- The public page is a standalone, script-free HTML document with server-rendered markdown and syntax highlighting. (Its download was removed on 2026-12-04.)
- Delivered: slice 2. The sharer previews the thread, picks a range minus exclusions (at most 500 in a row), may show their own name, and can rename the share after creating it.
- Delivered: slice 3. Owners and Admins list, rename and revoke any share in Settings → Shared chats; Members see their own. The deployment flag is gone: sharing is on everywhere.
- Delivered: slice 4. Agent Owners and Organization Owners/Admins share a channel, direct message or thread from the Conversations tab, always anonymized, with a warning for direct messages.
- Delivered: slice 5. A Platform Administrator takes any Share Link down from its URL in Platform Settings → Shared chats, recorded as `shared_transcript.taken_down` in the Organization's audit. The epic's planned slices are done.
- Deferred: hiding Share Links while an Organization is suspended. `CONTEXT.md` defines Organization suspension but the code does not implement it; when it lands, `SharedTranscriptRepository.read_public` needs one more condition.
- Dropped by decision: an Organization switch for sharing. Sharing is always allowed.
- Follow-ups from the 2026-12-04 review, left by decision: the render cache's key holds the request origin, so varying `X-Forwarded-Host` misses it (dropping it from the key also needs the page's absolute `og:image` URL to come from configuration, not the request, or one reader's forged host would be cached for all); a network reconnect refetches the share dialog's preview and clears the selection (`refetchOnReconnect: false`); the web app's and ingress's logs still record `/s/{token}`; the dialog compares participant labels with `toLocaleLowerCase` where the server uses `casefold`, so "Straße"/"STRASSE" pass the dialog and get the server's 400.
- Follow-ups from the 2026-12-05 security review, rated low: there is no cap on how many shares one person creates (each up to 1 MB); a rename, which changes the public title and unfurl, records no audit event; the `/s/{token}` Route Handler should check the token's shape before calling the API; rendering still runs on the web app's event loop, bounded to about half a second a page by the markdown budget (a worker thread would remove it); `AGENT_TOKEN_ENCRYPTION_KEY` encrypts both Agent credentials and Share Link tokens.
- Follow-up, shared with the Conversations tab: sharing from Conversations reads the channel's whole history to group it into threads, as each page of the Conversations tab already does (`find_all_channel_messages` with no bounds). Bounding it needs a thread-aware query for both; it goes in a separate PR after this branch.

## Changes

### 2026-12-05 — security review fixes

- Fixed: one share could block the web app's server for minutes. Markdown cost grows faster than its size (a 400-row table took 56 s; 20,000 nested quotes overflowed the stack and would have given a 500), and concurrent misses each rendered again. A message now renders as markdown only while the page is inside a 500 ms budget and the message is under 32,000 characters, 2,000 `|` and 100 levels of nesting; otherwise, or when rendering throws, it is plain text. Concurrent misses share one render, and a failed render answers with the 503 page. Tests: a page with an overflowing quote, a long message, a wide table and forty slow tables shows each as plain text; dropping the length cap, the pipe cap, the budget or the catch fails it. A script showed 30 concurrent misses render once.
- Fixed: made-up tokens spent the public read's global limit, so about 20 requests a second to unknown `/s/…` links made every link answer 429, and each one added a per-link bucket. The API now looks the token up first and charges the limits only for a link that reads. Test: 120 made-up reads in one instant, then the real link still reads (it got 429 before the fix).
- Changed: the unfurl image is the static `ui/public/share-card.png` (the same picture) instead of the `/s/card` route. That route was the repo's only `next/og` use, unauthenticated, and `next` 16.2.12 carries an advisory for remote code execution in `next/og`'s `ImageResponse`; its input was fixed, but a static file removes the question without upgrading Next. The page tests check the tag and that the image serves.
- Changed by decision (2026-12-05, replaces "restoring follows Permission, not who revoked" of 2026-12-04): a sharer may restore only a revocation they made, so they can't undo an Owner, Admin or Agent Owner pulling their link to contain a leak. Owners, Admins and Agent Owners still restore any. The check runs on the locked row. The lists return `revoked_by_me`, and Settings → Shared chats tells a sharer who revoked it themselves that they lost access, and anyone else that someone else revoked it and who can restore it. Tests: the sharer's restore of an Owner's revocation is 403 and the Owner's works; dropping the check fails two API tests. Playwright covers both notes.
- Fixed: addresses that name a workspace, server, chat or person were copied as written: a Slack workspace address without a path (`https://acme.slack.com`), `slack.com/app_redirect?team=…&channel=…`, Slack file hosts, Discord attachments and invites, Teams links, `wa.me/{number}` and WhatsApp group invites, `t.me/{username}` and `tg://user?id=…`. Each is now a "[Platform link]" placeholder, in code too; addresses end before trailing punctuation or a backtick. Ten new cases in the markup test, which fail without the change; an unrelated `slack.example.org` stays.
- Changed by decision (2026-12-05): an email Connection's conversations can't be shared. Its messages were copied as written, so quoted "On … jane@corp.com wrote:" blocks, signatures and phone numbers named people the share calls "User N". The preview and the share answer 400 and the Conversations tab hides Share for email; it can come back once quoted replies and signatures are stripped. Tests: both API calls are refused (they returned 200 before); Playwright finds no Share for the email conversation, and fails when the tab's check is removed.

### 2026-12-04 — review fixes and the merge with staging

- Merged `origin/staging`; the migration now follows staging's head (`c4e81d07a6f3`), so there is one Alembic head, and the navigation test counts both new Platform Settings sections.
- Fixed: removing the only link on the last page of Shared chats (revoking or restoring it) left "No live links." with no pager; the page now steps back to the new last one.
- Fixed: Copy link on the created link toasts a refused clipboard write instead of failing silently.
- Fixed (signoff review): on Teams the person most often mentioned first was taken for the Agent, so "<at>Jane Doe</at> can you approve?" read "@Ella can you approve?"; a Teams mention is now the Agent's only when it is the Agent's name. On WhatsApp a sender stored as a JID (`14155551234@s.whatsapp.net`) now counts as their number, so they are not taken for the Agent either. Each has a test that fails without the fix.
- Known limits, published as written and visible in the preview: Telegram usernames under five characters and Telegram mentions inside code. (`t.me/…` links are rewritten since 2026-12-05.)
- Tests added for gaps the review found: the list stub pages like the API; Shared chats pages through 26 links, steps back when the last page empties, and starts a new tab on its first page; the dialog selects the latest messages that fit and refuses a longer run; a conversation preview ignores another Connection's link on the same channel id. Each fails when its guard is removed.
- Evidence: 128 Shared Transcripts API tests and all Shared Transcripts Playwright tests pass; `make check-api check-migrations lint-ui check-ui` is clean.

### 2026-12-04 — Teams, WhatsApp and Telegram mentions anonymized

- Fixed (review finding): only Slack and Discord mentions were rewritten, so a shared Teams channel showed `<at>Jane Doe</at>` as Jane Doe's name, and WhatsApp and Telegram kept `@phone-number` and `@username`. All three now become "@someone", or "@{Agent}" for the Agent's own (a Telegram Agent only by a username ending in "bot"). Plain-text mentions are matched only after a space or punctuation, and Telegram's stay as written in code.
- Unverified: the stored form for these platforms follows their documented mention formats; the local data had no such messages. Checking a real Teams, WhatsApp and Telegram row would confirm it.
- Evidence: 12 unit tests (9 failing before the change); removing the "bot" rule or the code exception each fails its test. 127 Shared Transcripts API tests pass; `make check-api` is clean.

### 2026-12-04 — Shared chats as a table

- Changed by decision (option A of the mock-ups): Settings → Shared chats and the Agent's Shared chats tab were a long list of cards, live and revoked mixed. They are now a table with Live and Revoked tabs, each with its count, and a title search. A row shows the title, the Agent (in Settings), platform and size, when it was shared and by whom, and views. A live row's title is its link, opening in a new tab with an icon after it; beside it are a Copy icon and a ⋯ menu with Rename and Revoke…. Revoked rows have Restore. On a phone the columns fold into the row and long titles are cut short.
- Added: the list endpoints take `status` (`LIVE` or `REVOKED`) and `q` (a title search, literal and case-blind), and return `live_count` and `revoked_count`. A deleted Agent's links count as revoked. Without the new parameters the lists answer as before.
- Evidence: four API integration tests (each tab and both counts; title search ignoring case and spaces, `%` matched literally; a deleted Agent's link under Revoked; the Agent list filters too). Playwright: the Settings and Agent tab tests now go through the tabs, the search and the row menu, with a fixed clock in UTC, and a 390-wide test keeps the table on screen with a long title cut short (it fails without the truncation). 42 Shared Transcripts Playwright tests pass; `make lint-ui check-ui` is clean. Checked in the local app on Ella's Shared chats tab at 1280 and 390 wide; at 390 the table fits, while the Agent header above it (model name and badges) is wider than the screen; that header is not touched by this branch (follow-up).

### 2026-12-04 — links shared before, as one bar

- Changed by decision: the "Shared before" list took a third of the dialog, repeated identical default titles, and, expanded, pushed the dialog wider than its frame. It is now one bar: how many links and when the latest was made, Copy latest (Copy link for one), and an "All links" menu listing each by day and time ("Today, 16:42", "Yesterday, 09:02", "20 Nov, 10:00"), views, size and title, with Open and Copy.
- Added: "Manage links" at the foot of the menu, which now shows for a single link too. It opens the Agent's Shared chats tab for an Agent Owner, or Settings → Shared chats for an Agent Editor, who sees only their own shares.
- Evidence: the dialog tests now copy the latest link, open the menu and copy an older one, check the day and time labels with a fixed clock in UTC, and show a single link without a menu; all 7 dialog tests and 43 Shared Transcripts Playwright tests pass, `make lint-ui check-ui` is clean. In the local app, Ella's Web Chat (5 links) checked at 1280 and 390 wide, the menu open, with no horizontal overflow.

### 2026-12-04 — links shared before, in the share dialog

- Added: the share dialog lists the live links already shared from the same Web Chat thread, channel or thread under "Shared before", each with Copy and Open, so a sharer can copy one instead of making another. The previews return them as `shares` (newest first, at most 20); no new endpoint, so each preview's own permission check covers them. Revoking stays in Shared chats.
- Evidence: two API integration tests (a Web Chat thread lists only the caller's live links from it, not a revoked one, another thread's or another Member's; a channel lists its threads' links too, a thread only its own) and two Playwright tests (copying an earlier link puts its full URL on the clipboard; no section without links), each failing before the change. 76 Shared Transcripts API tests and 42 Playwright tests pass; `make check-api lint-ui check-ui` is clean. Checked in the local app with Ella's Web Chat: 5 links, 3 shown with "Show all 5".

### 2026-12-04 — no download of the public page

- Removed by decision: the "Download HTML" button and `/s/{token}/download`, with the copy that embedded the fonts as data URIs. Readers had no use for it, and the page is the only copy. A takedown still accepts an old `/download` URL, since the parser only looks for `/s/{token}`.
- Evidence: a new page test finds no download link and a 404 at `/s/{token}/download`; it failed before the change. All 40 Shared Transcripts Playwright tests and the takedown API tests pass, `make lint-ui check-ui` is clean, and the local Web Chat share's page has no download link.

### 2026-12-04 — a Web Chat share in a card

- Changed by decision: messages outside a thread, which is all of a Web Chat share, now sit in the same card as a thread, without its header. A Web Chat share has one conversation, so there is nothing to fold, and its message count is already in the page header.
- Evidence: a new page test finds the Web Chat share in one card set apart from the page, and the threads test finds the message outside a thread in a card with no header; both failed before the change. All 41 Shared Transcripts Playwright tests pass, `make lint-ui check-ui` is clean. Screenshots of the local Web Chat share checked at 1440 light and 390 dark, with no script and no console errors.

### 2026-12-04 — lists without blank lines on the public page

- Fixed: a list whose items hold a paragraph or a nested list (a blank line between items, as Agents often write) showed an empty line before each item's text and between nested bullets. Message text keeps its line breaks (`white-space: pre-line`), so the newlines the markdown renderer leaves between a list's blocks were drawn. A rehype step now drops them inside `ul`, `ol` and `li`; a line break between two pieces of text in an item still shows.
- Evidence: a new page test measures a loose list with nested bullets and a two-line item; it failed before the fix. All 40 Shared Transcripts Playwright tests pass, `make lint-ui check-ui` is clean, and the staging-shaped `#qa-ttest` reply checked in a screenshot.

### 2026-12-04 — threads as cards on the public page

- Changed by decision: the page's outer box is gone and each thread sits in its own rounded card, replacing the divider pill. The header shows "Thread · N messages" and the speakers' avatars; a folded card shows the thread's first line. That line prefers a person's message with words besides mentions, so threads that open with a bare "@Ella" and the Agent's identical intro still differ when they can.
- Evidence: the page spec's thread test checks the card header, the avatars, the folded first line and the speakers' names for screen readers; all 39 Shared Transcripts Playwright tests pass, `make lint-ui check-ui` is clean. Screenshots of the local Slack and Web Chat shares checked at 1440 and 390, light and dark, with no script and no console errors.

### 2026-12-04 — a theme switch on the public page

- Added: a light/dark switch in the page header, with no script. A hidden checkbox and CSS `:has()` flip whichever theme the system chose; the dark colors live in one block that both the media query and the switch use. The choice isn't remembered across reloads, because the page stores nothing. The downloaded copy has the switch too.
- Evidence: a new Playwright test starts on a light and on a dark system, uses the switch, checks the background and the switch's name each way, and finds no script; it failed before the change. All Shared Transcripts Playwright tests pass. Screenshots of a real local share at 1440 and 390 checked.

### 2026-12-04 — the public page reads as a chat

- Changed by decision: the page dropped the numbered rows, the table borders and the orange offset shadow, which read like a log. People's messages are bubbles on the right in a muted tint per person; the Agent's are on the left beside its avatar. Threads open under a divider pill naming who spoke. One layout for Web Chat and Conversations shares, chosen over a feed for channels and over cards per thread (9 of the 17 threads in the staging `#qa-ttest` data start with a bare "@Ella", so a card titled by its first line can't tell them apart).
- Kept: no script, the same CSP with one hashed stylesheet, markdown and highlighting, folding threads, the download. Message times are not shown; shares don't store them.
- Evidence: the page spec's thread test now checks the tints, the avatar number, which side each speaker is on and folding, and a new test checks the speaker shows only when it changes; all 38 Shared Transcripts Playwright tests pass. Screenshots of real staging-shaped shares (Web Chat and Slack) checked at 1440 and 390, light and dark, with no script on the page and no console errors.

### 2026-12-04 — labels for people in a Conversations share

- Added by decision: a Conversations sharer may label each person ("Customer", "Support lead") instead of "User N". Labels are keyed by the share's own numbering and copied into the snapshot as text, so no schema change. The API refuses duplicate labels (ignoring case, counting the default "User N"), the Agent's name, keys for no one in the share, and labels on a Web Chat share; over 40 characters is 422. Real names are never filled in for the sharer.
- Changed: a Conversations share dialog now has Messages and People tabs, because the new section crowded the single column. The People tab shows a red dot while a label can't be used, and Create link stays disabled. Web Chat keeps its single column. The dialog now scrolls when taller than the window; at 1280×720 its footer had been cut off.
- Evidence: 4 new API tests in `test_shared_transcripts_labels.py` failed before the change (the field was rejected) and pass with it; all 109 Shared Transcripts API tests pass. A new Playwright test labels two people, hits both refusals, leaves a message out, and checks the request; the two share-dialog specs pass (10 tests). `make check-api lint-ui check-ui` clean. Screenshots checked at 1280 and 390 wide.

### 2026-12-04 — search in the share dialog

- Added: a search box above the dialog's messages. It matches message text and the sender's label or name; a match in a thread shows the whole thread. While searching, "Select all" becomes "Select only these", which selects exactly the messages shown, and a shift-click run skips hidden messages. No API change.
- Evidence: two new Playwright tests (a channel searched down to one thread and shared alone; shift-click while searching) failed before the change and pass with it, with the other 7 tests in both specs. With the hidden-message skip removed, the shift-click test fails. `make lint-ui check-ui` clean.

### 2026-12-03 — scoped review of the last fixes

- Fixed: making the rewrite skip code had narrowed the "any other scheme" rule in prose too, so `<zoommtg://…&pwd=…|Join>`, `ftp:` and `webcal:` links showed their full target. Every other scheme again gives its label or "[link]" in prose. Inside code only `slack:`, `tel:`, `sms:`, `callto:` and `skype:` are hidden.
- Fixed: a sharer restoring a share of a deleted Agent, or a taken-down one, was told they had lost access (403). The Permission verdict is now weighed after those checks, so they get the 409 that says why.
- Kept as is: a lone ```` ``` ```` with no closing fence makes the rest of the message code, so its link brackets and `<!here>` stay as written. Nothing that carries an id is affected.
- Evidence: 35 unit tests in `test_shared_transcript_snapshot.py` and 11 API tests in `test_shared_transcripts_links.py` passed. Before its fix, each new test failed: the scheme case and a Member restoring a deleted Agent's share (403, expected 409).

### 2026-12-03 — restoring follows Permission

- Changed by decision (replaces "a sharer may restore only a revocation they made", below): restoring follows Permission, not who revoked. Owners, Admins and the Agent's Agent Owners may restore any share; its sharer may restore it while they still hold the Permission they shared with (`agent.update` for Web Chat, `agent.conversation.share` for a Conversation), else 403. A sharer who lost access can still revoke. `can_restore` uses the same rule, and Settings → Shared chats says "You no longer have access to share from this Agent". The repository's who-revoked check under the lock is gone with the rule, which also settles the open question about a manager's revoke of an already revoked share.
- Evidence: 10 API tests in `test_shared_transcripts_links.py` passed, including a sharer restoring what an Owner revoked and a sharer without Agent access revoking (204) but not restoring (403, `can_restore` false); dropping the sharer's Permission check fails the latter. 8 Playwright tests in the Settings and Agent tab specs passed.

### 2026-12-03 — second review's fixes

- Fixed: Slack workspace addresses (permalinks, files) and Discord message links still put the workspace or server and channel ids on the page, as did `<#D…>`, `slack://` and `tel:` links, Slack dates and Discord slash commands and sounds. All are rewritten.
- Fixed: Settings → Shared chats told a Member who is an Agent Owner they couldn't restore a share of that Agent which the API would restore; `can_restore` now uses the same rule as restoring. Who revoked a share is now checked under the row lock, so a revocation made during a sharer's restore is never undone by them.
- Fixed: two readers missing the same page at once counted its size twice, and enough of them emptied the render cache for good. A hung API now gives the 503 page after 10 seconds, and so does a 200 the page can't read.
- Changed: the takedown form says a link that was already revoked is now taken down and can't be restored.
- Open question, since settled (restoring follows Permission, above): a manager's revoke of a share its sharer already revoked is a no-op, so the sharer can still restore it.
- Fixed after: inside code only markup that carries an id is rewritten, so `curl <https://…>` and XML keep their brackets; the other-scheme rule names its schemes (`slack`, `tel`, `sms`, `callto`, `skype`) rather than any `<word:…>`. The render cache sizes entries in UTF-8 bytes; a script filling it with 96 MB of non-Latin pages evicted the first under the new rule and kept all of them under the old.
- Evidence: Shared Transcripts API suites and the snapshot unit tests passed; the new Agent Owner `can_restore` test fails with the old list rule. Playwright: the 503 page for a 200 that isn't JSON; the takedown form's wording. A script reproducing the cache drift rendered one key 5 times in 5 reads before the fix and once after. The 10-second timeout is not exercised by a test.

A review of the branch found these; each fix has a test.

- Fixed: a Platform Administrator's takedown of a link the Organization had already revoked recorded nothing and left it restorable. It now sets `taken_down_at` and records `shared_transcript.taken_down` on a revoked share too; a second takedown records nothing.
- Changed by decision: a sharer may restore only a revocation they made. One by an Owner, Admin or Agent Owner answers 403 "Ask them to restore it"; those roles may restore any. The lists return `can_restore`, and Settings → Shared chats offers Restore only where it holds, saying who revoked the others.
- Fixed: a message that arrived between the preview and Create link could be published unseen. The dialog sends `included_message_ids`, which must equal what the range holds, or the API answers 400 "The conversation changed since you previewed it".
- Fixed: rendering a Share Link page had no bound. A share holds at most 1 MB of text; only code blocks that name a language and are at most 20,000 characters are highlighted (no guessing); rendered pages are cached per process (32 documents, 64 MB). Measured worst case: about 2.4 s for a first render, 25 ms cached.
- Fixed: Slack channel, user-group, `<!here>`-style and link markup, and Discord role, channel and custom-emoji markup, reached the page with their ids. They are rewritten like mentions.
- Fixed: a Conversations share with no title was named after its first message, quoting a person in the audit log, the unfurl card and a takedown answer. It is now "Conversation with {Agent}".
- Fixed: when the API couldn't be reached a Share Link page was Next's 500, and an API 5xx showed "not found". Both now answer a 503 page that says the chat can't be shown right now, with `Retry-After: 30`.
- Fixed: GFM table alignment was written as an inline style, which the page's policy blocks. It is an `align-*` class now.
- Fixed: wording left from before links were kept (the dialog's comment, a test called "…is permanent", slice 1's flag in Current state).
- Documented: one client reading a link in a loop keeps it busy for every reader, since the limit is per link and per process. Accepted until the ingress passes client addresses.
- Not done, by question: bounding the channel read (see Current state). The Conversations tab loads the same whole history on each page, so bounding only sharing would not reduce the load, and a correct bound changes both.
- Evidence: 92 API tests in the Shared Transcripts, snapshot and public API contract suites passed; ruff and ty clean. New: the takedown-of-a-revoked-link, restore-rule, `can_restore`, included-ids, 1 MB, markup and default-title tests. Playwright: the 503 page (500 and dropped connection), table alignment, highlighting limits, Restore offered only where allowed; removing the fetch guard fails the 503 tests (500 and 404), removing the alignment step fails its test. `tsc`, `pnpm lint` and the full Playwright suite passed (1478, 5 skipped).

### 2026-12-03 — links in the lists, and restoring a revoked share

- Changed by decision (reverses "the token is stored only as its SHA-256, shown once" and "revoking is permanent"): each share keeps its token encrypted (`token_encrypted`, the existing Fernet key) beside the hash, and both lists return the Share Link's `path`, shown with Open and Copy to everyone who may revoke the share. `POST …/shared-transcripts/{id}/restore` reopens the same link and records `shared_transcript.restored`. A Platform Administrator's takedown sets `taken_down_at`, shows as "Taken down" and can't be restored (409), nor can a deleted Agent's share. The migration `b3f1c7a2d940` gains both columns in place, since it is unreleased.
- Risk accepted: a database leak together with the encryption key exposes every live link, as it already would the Agents' secrets. Restoring a share revoked because its link leaked reopens that link.
- Evidence: 5 API integration tests (the path in both lists and no readable token in the row; restore reopens the link, is idempotent and recorded once; a takedown is `TAKEN_DOWN` and 409; a deleted Agent's share is 409; a Member without access 404, an Agent Owner 200). Removing the takedown check fails its test. 2 Playwright tests (open and copy the link; restore a revoked share, no Restore on a takedown); the full Playwright suite passed (1473). On the local stack the list returned both paths, `TAKEN_DOWN` for the takedown, and restoring it answered 409.

### 2026-12-03 — an Agent's Shared chats

- Delivered: a Shared chats tab on the Agent page (after Conversations), listing every share of that Agent with who made it, for holders of `agent.conversation.share`; `GET /organizations/{org}/agents/{agent_id}/shared-transcripts`. Settings → Shared chats is unchanged.
- Changed by decision (amends the brief's "the sharer, Organization Owners/Admins and Platform Administrators can revoke"): an Agent Owner may revoke any share of their Agent, since they can already publish its conversations. They may also rename them, under the same rule. The audit event's actor is the Agent Owner.
- Evidence: 4 API integration tests (an Agent Owner who is a Member sees a share made by someone else and nothing of another Agent; Editor 403, no access 404, Admin 200; an Agent Owner renames and revokes someone else's share, recorded as theirs; another Agent's share is 404). Removing the Agent Owner rule fails the rename-and-revoke test. 2 Playwright tests (the tab lists and revokes, an Editor has no tab); the full Playwright suite passed (1471).
- Fixed: `app-navigation.spec.ts` counted 9 Platform Settings sections; the takedown section makes 10. Slice 5's run missed it.

### 2026-12-03 — slice 5: Platform Administrator takedown

- Delivered: `POST /platform/shared-transcripts/takedowns` with `{"link"}` (page URL, download URL, path or bare token), Platform Administrators only. It revokes the share in whichever Organization holds it and answers with the title, Agent and Organization names and `already_revoked`; there is no list or search. Platform Settings → Shared chats has a paste field and a confirm step.
- Decisions within the spec: a separate event, `shared_transcript.taken_down`, rather than `shared_transcript.revoked`, so the audit says the platform did it. It is Organization-scoped so the Organization's Owners and Admins see it; the actor is a User with no Organization and is displayed by email, as other Platform Administrator actions on an Organization are (Tier holds). A takedown of a link already revoked answers 200 with `already_revoked: true` and records nothing; an unknown token is 404 and a link without one is 400. In the Organization's list a taken-down share reads "Revoked".
- Evidence: 7 API integration tests (takedown from each of the four link forms with the public read then 404, the list showing it revoked and one audit event whose actor has no Organization; a second takedown and a takedown of a Member-revoked link record nothing; unknown 404 and malformed 400; the sharing Owner and a Member 403). Removing the no-Organization actor or the already-revoked check fails 5 of them. 3 Playwright tests (confirm before the request, the trimmed link sent, the result line; already revoked; the API's 404 reason under the field with the link kept). On the local dev stack: a fresh share read 200, the takedown returned 200 then `already_revoked` on its `/download` URL, the link then read 404, a dashboard URL was 400, and the outbox held one `shared_transcript.taken_down` with no actor Organization.
- Not done: a separate "Taken down" status in the Organization's list; a takedown shows as "Revoked". (Done later, with links in the lists.)
- Delivered after: the not-found page in the page's look (404 badge, a panel listing every reason a link stops working without saying which, the Agent Barn band). A taken-down link answers it with 404 like any other. The not-found Playwright test checks the reasons, the band and the brand link.

### 2026-12-03 — threads, one-line messages and clean mentions on the public page

- Delivered: mockup C2 from trying slice 4 on staging data, where the page read as a long column of separate rows. Threads keep their shape: each message is stored with its thread's number in the share, and the page groups them under a "Thread NN · N messages" bar that folds with `<details>`. Each message is one compact row (number, sender, text); the title and type are smaller.
- Changed: people are "User N" instead of "Participant N", everywhere (Web Chat too). Slack and Discord mentions in a Conversations share become "@someone" or "@{Agent}"; the Agent's id is inferred because it isn't stored. The migration `b3f1c7a2d940` gains `shared_transcript_message.thread` in place, since it is unreleased.
- Evidence: integration tests for thread numbers (a thread share, a channel with a lone message and two threads) and mentions (preview and share, no id or `|name` left); both fail when the change is removed. A Playwright test checks thread bars, numbering, reply rows, sender and text on one line, and folding without script. On the local copy of Ella's `#qa-ttest` (67 messages): 16 threads and one lone message, no raw mention left, fonts loaded, no horizontal scroll.
- Delivered after: the share dialog's preview shows the same thread bars, from `thread_root_id` on each preview message, numbered as the share will number them. Not done: phone width not checked in a browser this time; the stacked layout is CSS only.

### 2026-12-03 — slice 4: share from Conversations

- Delivered: the Agent Permission `agent.conversation.share` on the locked Agent Owner role (seeded in migration `b3f1c7a2d940`, reported in `allowed_actions`, phrased "Share conversations" and listed as sensitive in the access dialog); `source.kind = "CONVERSATION"` on create (`connection_id`, `channel_id`, optional `thread_root_id`) and `GET …/shared-transcripts/conversation-preview`; "Share channel", "Share direct message" and "Share thread" in the Conversations tab, opening the same dialog with participant numbers and the sharer-only names, renumbered as messages are left out.
- Decisions within the spec: a new Agent Permission rather than reusing `agent.update`, following `agent.memory.manage`; a channel or DM share holds every thread, root then replies, in the Conversations tab's order, and a thread is named by its root message id; retired Connections can be shared; the preview window is the latest 1,000 messages, as for Web Chat.
- Changed: the share request's `source` is a union on `kind` (`WEB_CHAT_THREAD` or `CONVERSATION`). `operations-v1.json` now lists the Shared Transcript operations; it had been missing them since slice 1, which failed `test_public_api_contract.py`.
- Fixed after trying it on staging data: a channel share first held only the thread roots. Staging's Slack data keeps nearly every exchange in a thread (the root carries its own timestamp as its thread id), so sharing `#qa-ttest` published 17 bare `<@U…>` mentions and none of the Agent's answers. It now holds all 67 messages. The integration test uses that shape and failed before the fix.
- Not done: names or platform mentions written inside a message (for example Slack's `<@U…>`) are copied as written. The dialog tells the sharer to leave such messages out.
- Evidence: 8 API integration tests (thread share anonymized and frozen, a channel's top-level messages, preview names and numbers, a range renumbered from 1, a Telegram DM, the permission matrix with Editor and Viewer 403, no access 404 and Agent Owner, Member Owner and Admin 201, `show_own_name` refused, unknown sources 404); the permission test fails when the Owner grant is removed. 3 Playwright tests (an Owner shares part of a thread with the exact preview params and request body, a DM shows the warning, an Editor sees no share button) plus the existing dialog and Settings specs.

### 2026-12-03 — the public page in the agentbarn.dev look

- Delivered: direction D from the design exploration (A's landing hero and offset-shadow panel, B's numbered reading column). The header carries the barn mark, Download HTML and, with self-signup, Get started; a dark sign-up band closes the page. The not-found and busy pages and the `/s/card` unfurl image share the look.
- Changed: the policy adds `font-src 'self'` for General Sans (400, 600, 700) and IBM Plex Mono (400, 600) in `ui/public/fonts/share/`, about 100 KB, copied from agentbarn.dev. The barn mark is redrawn as an inline SVG from the landing icon. The header line now reads "with {Agent}" instead of "A conversation with {Agent}".
- Changed: a downloaded copy embeds the five fonts as data URIs (about 140 KB) under its own policy (`font-src data:` and that stylesheet's hash), so it reads the same offline.
- Not done: the unfurl card uses the image renderer's default font, which has no WOFF2 support.
- Evidence: the page tests pass (9, including the font route and a download opened offline with all five fonts loaded; that test fails when the embedding is removed), on the dev server and a production build, including no off-origin request; screenshots checked in light, dark, at phone width (no horizontal scroll), the not-found page and the card, with both fonts reported loaded and no console errors.

### 2026-12-03 — slice 3: the Organization's shares

- Delivered: `GET /organizations/{org}/shared-transcripts` (paged, newest first, status and views); the Organization Permission `shared_transcript.manage` (Owners and Admins), which lets them list everyone's shares and rename or revoke any; Settings → Shared chats, visible to every Member, with rename and revoke.
- Changed: removed `SHARED_TRANSCRIPTS_ENABLED`, its Helm value and `.env.spec` entry, and `GET …/shared-transcripts/availability`; the Share chat button now needs only `agent.update` and a non-empty thread. The permission is seeded in the feature's own (unreleased) migration `b3f1c7a2d940`. The rate-limit test now freezes the clock, since a slow run refilled the bucket and failed it.
- Decisions: no Organization sharing switch (sharing is always allowed); Organization suspension deferred until it exists; the deploy flag removed.
- Evidence: API integration tests for Admin rename, Owner revoke (audit actor is the Owner), another Member refused, the Owner's list (statuses, sharer, order), a Member's own list, paging and views, a deleted Agent's share, another Organization's empty list; the exact role-permission matrix test updated. 3 Playwright tests for the Settings panel (Owner renames and revokes with the exact requests, Member view without sharer names, empty state), plus the existing dialog and page specs and 209 neighbouring specs (agent detail, Agent sharing, navigation, settings panels, RBAC UI) passing.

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
