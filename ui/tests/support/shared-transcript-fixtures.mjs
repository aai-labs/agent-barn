// Share Link fixtures served by the stub backend and asserted by shared-transcript-page.spec.ts.
// Tokens have the real shape: 43 URL-safe characters.

export const SHARE_TOKENS = {
  hostile: "hostileTranscriptToken_0123456789abcdefghij",
  busy: "busyTranscriptToken_0123456789abcdefghijklm",
  unknown: "unknownTranscriptToken_0123456789abcdefghi",
};

const HOSTILE_PARTICIPANT_MESSAGE = [
  "Here is my page: <script>window.__pwned = true</script>",
  "",
  '<img src="https://tracker.example/pixel.png" onerror="window.__pwned = true">',
  "",
  "![a cat photo](https://tracker.example/cat.png)",
  "",
  "[click me](javascript:window.__pwned=true) and [relative](/agents) and [docs](https://example.com/docs)",
  "",
  "<iframe src=\"https://evil.example\"></iframe>",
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
].join("\n");

export const PUBLIC_TRANSCRIPTS = {
  [SHARE_TOKENS.hostile]: {
    title: "Fixing the greeting <b>bug</b>",
    agent_name: "Support Bot",
    platform_key: "web",
    shared_at: "2026-12-03T09:30:00Z",
    messages: [
      { from_agent: false, sender_label: "Participant 1", content: HOSTILE_PARTICIPANT_MESSAGE },
      { from_agent: true, sender_label: "Support Bot", content: AGENT_REPLY },
    ],
    show_signup_cta: true,
  },
};
