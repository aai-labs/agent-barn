// Share Link fixtures served by the stub backend and asserted by shared-transcript-page.spec.ts.
// Tokens have the real shape: 43 URL-safe characters.

export const SHARE_TOKENS = {
  hostile: "hostileTranscriptToken_0123456789abcdefghij",
  busy: "busyTranscriptToken_0123456789abcdefghijklm",
  unknown: "unknownTranscriptToken_0123456789abcdefghi",
  threads: "threadTranscriptToken_0123456789abcdefghijk",
  code: "codeTranscriptToken_0123456789abcdefghijklm",
  failing: "failingTranscriptToken_0123456789abcdefghij",
  unreachable: "unreachTranscriptToken_0123456789abcdefghij",
  garbled: "garbledTranscriptToken_0123456789abcdefghij",
  heavy: "heavyTranscriptToken_0123456789abcdefghijkl",
  // Not a token's shape: the stub serves a transcript for it anyway, so the page proves it
  // refuses the shape itself rather than asking the API.
  malformed: "not-a-token",
};

const LONG_LINE = "const total = items.filter((x) => x.ok).map((x) => x.value).reduce((a, b) => a + b, 0);\n";

const HOSTILE_PARTICIPANT_MESSAGE = [
  "Here is my page: <script>window.__pwned = true</script>",
  "",
  '<img src="https://tracker.example/pixel.png" onerror="window.__pwned = true">',
  "",
  "![a cat photo](https://tracker.example/cat.png)",
  "",
  "[click me](javascript:window.__pwned=true) and [relative](/agents) and [docs](https://example.com/docs)",
  "",
  '<iframe src="https://evil.example"></iframe>',
  "first line",
  "second line",
].join("\n");

const AGENT_REPLY = [
  "## Summary",
  "",
  "Sure. Here is the **fix**:",
  "",
  "```python",
  "def greet(name: str) -> str:",
  '    return f"Hello, {name}"',
  "```",
  "",
  "| Step | Status |",
  "| ---- | ------ |",
  "| Build | done |",
  "",
  "- [x] Tests pass",
  "",
  "1. **SBP-564**: Fix paragraph breaks",
  "   - Type: Bug",
  "   - Status: QA",
  "",
  "2. **SBP-558**: Auto-submit quiz answers",
  "   - Type: Bug",
  "",
  "- Kept on",
  "  two lines",
].join("\n");

export const PUBLIC_TRANSCRIPTS = {
  [SHARE_TOKENS.hostile]: {
    title: "Fixing the greeting <b>bug</b>",
    agent_name: "Support Bot",
    platform_key: "web",
    shared_at: "2026-12-03T09:30:00Z",
    messages: [
      { from_agent: false, sender_label: "User 1", content: HOSTILE_PARTICIPANT_MESSAGE },
      { from_agent: true, sender_label: "Support Bot", content: AGENT_REPLY },
    ],
    show_signup_cta: true,
  },
  [SHARE_TOKENS.threads]: {
    title: "Billing export",
    agent_name: "Ella",
    platform_key: "slack",
    shared_at: "2026-12-03T09:30:00Z",
    messages: [
      { from_agent: false, sender_label: "User 1", content: "Morning all", thread: null },
      { from_agent: false, sender_label: "User 2", content: "@Ella billing export is failing", thread: 1 },
      { from_agent: true, sender_label: "Ella", content: "Which account?", thread: 1 },
      { from_agent: false, sender_label: "User 2", content: "Acme", thread: 1 },
      { from_agent: false, sender_label: "User 1", content: "  @Ella ", thread: 2 },
      { from_agent: true, sender_label: "Ella", content: "Thanks, @someone.", thread: 2 },
      { from_agent: false, sender_label: "User 1", content: "Deploy is **done**", thread: 2 },
    ],
    show_signup_cta: false,
  },
  [SHARE_TOKENS.code]: {
    title: "Code blocks",
    agent_name: "Ella",
    platform_key: "web",
    shared_at: "2026-12-03T09:30:00Z",
    messages: [
      { from_agent: true, sender_label: "Ella", content: "```\nconst unnamed = 1;\n```" },
      { from_agent: true, sender_label: "Ella", content: "```js\nconst named = 1;\n```" },
      { from_agent: true, sender_label: "Ella", content: "```js\n" + LONG_LINE.repeat(300) + "```" },
      {
        from_agent: true,
        sender_label: "Ella",
        content: "| Plan | Seats | Price |\n|:-----|:-----:|------:|\n| Team | 5 | $40 |",
      },
    ],
    show_signup_cta: false,
  },
  [SHARE_TOKENS.heavy]: {
    title: "Heavy markdown",
    agent_name: "Ella",
    platform_key: "web",
    shared_at: "2026-12-03T09:30:00Z",
    messages: [
      { from_agent: true, sender_label: "Ella", content: "**Fine** to render" },
      // Nested deep enough to overflow the stack while rendering.
      { from_agent: false, sender_label: "User 1", content: ">".repeat(20_000) + " deep" },
      { from_agent: true, sender_label: "Ella", content: "**Too long** " + "word ".repeat(7_000) },
      { from_agent: true, sender_label: "Ella", content: "**Too many cells**\n\n" + "| a ".repeat(2_001) },
      { from_agent: true, sender_label: "Ella", content: "| a | b |\n| - | - |\n| 1 | 2 |" },
      // Few pipes, but every short line below the header becomes a row as wide as it is.
      {
        from_agent: true,
        sender_label: "Ella",
        content: "| a ".repeat(1_000) + "\n" + "|-".repeat(1_000) + "\n" + "a\n".repeat(3_000),
      },
    ],
    show_signup_cta: false,
  },
};

PUBLIC_TRANSCRIPTS[SHARE_TOKENS.malformed] = PUBLIC_TRANSCRIPTS[SHARE_TOKENS.threads];
