/**
 * The Share Link page's stylesheet, in the agentbarn.dev look: General Sans and IBM
 * Plex Mono, ink on stone, and the conversation as a chat: people on the right in a tint
 * of their own, the Agent on the left. The policy allows no inline style attribute, so
 * nothing per transcript is styled inline: people's tints are classes, p1 to p6. The page
 * sits under the dashboard's root layout, so these rules also undo the Tailwind reset
 * where it differs (list markers, link underlines).
 *
 * The fonts come first, from `fontFaces`: the page links them from /fonts/share on its
 * own origin.
 */

/** The font files in `web/public/fonts/share`. */
export const TRANSCRIPT_FONTS = [
  { family: "General Sans", weight: 400, file: "general-sans-400.woff2" },
  { family: "General Sans", weight: 600, file: "general-sans-600.woff2" },
  { family: "General Sans", weight: 700, file: "general-sans-700.woff2" },
  { family: "IBM Plex Mono", weight: 400, file: "ibm-plex-mono-400.woff2" },
  { family: "IBM Plex Mono", weight: 600, file: "ibm-plex-mono-600.woff2" },
] as const;

export type TranscriptFont = (typeof TRANSCRIPT_FONTS)[number];

/** One @font-face rule per font, each loaded from the URL `source` gives it. */
export function fontFaces(source: (font: TranscriptFont) => string): string {
  return TRANSCRIPT_FONTS.map(
    (font) =>
      `@font-face { font-family: "${font.family}"; src: url(${source(font)}) format("woff2"); font-weight: ${font.weight}; font-display: swap; }`,
  ).join("\n");
}

/** The colors that change in dark mode, and their light values to switch back to. */
const DARK = `
  --bg: #17181b;
  --paper: #202125;
  --stripe: #25262b;
  --ink: #f5f5f3;
  --stone: #a5a7ad;
  --line: rgba(245, 245, 243, 0.16);
  --rule: rgba(245, 245, 243, 0.10);
  --frame: #5d5f65;
  --orange-text: #ff8a57;
  --chip: #2a2b30;
  --chip-line: #3a3b40;
  --code-bg: #111214;
  --band: #0f1012;
  color-scheme: dark;
`;
const LIGHT = `
  --bg: #f5f5f3;
  --paper: #ffffff;
  --stripe: #f9f9f7;
  --ink: #17181b;
  --stone: #5d5f65;
  --line: rgba(23, 24, 27, 0.16);
  --rule: rgba(23, 24, 27, 0.10);
  --frame: #17181b;
  --orange-text: #c24a12;
  --chip: #f5f5f3;
  --chip-line: #e6e5e2;
  --code-bg: #17181b;
  --band: #17181b;
  color-scheme: light;
`;

export const TRANSCRIPT_STYLES = `
:root {
  --sans: "General Sans", ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, "SF Mono", Menlo, Consolas, "DejaVu Sans Mono", monospace;
  --bg: #f5f5f3;
  --paper: #ffffff;
  --stripe: #f9f9f7;
  --ink: #17181b;
  --stone: #5d5f65;
  --line: rgba(23, 24, 27, 0.16);
  --rule: rgba(23, 24, 27, 0.10);
  --frame: #17181b;
  --orange: #ee5a1c;
  --orange-text: #c24a12;
  --amber: #f6b51b;
  --chip: #f5f5f3;
  --chip-line: #e6e5e2;
  --code-bg: #17181b;
  --code-ink: #f5f5f3;
  --band: #17181b;
  --band-ink: #f5f5f3;
  --band-dim: #c9c8c4;
  --hl-keyword: #f6b51b;
  --hl-string: #a8d8b0;
  --hl-number: #f4a37a;
  --hl-comment: #9a9ca2;
  --hl-title: #8fc2f4;
  --hl-type: #f0cf7a;
  --hl-attr: #f4a37a;
  --hl-meta: #b5b7bc;
  --hl-add-bg: #1f3325;
  --hl-del-bg: #3a2222;
  --person-1: #6366f1;
  --person-2: #0891b2;
  --person-3: #65a30d;
  --person-4: #c026d3;
  --person-5: #d97706;
  --person-6: #e11d48;
}
@media (prefers-color-scheme: dark) {
  :root { ${DARK} }
}
/* The header's theme switch flips whichever theme the system chose, with no script. A
   browser without :has() skips these rules and keeps the system's theme. */
@media (prefers-color-scheme: light) {
  :root:has(#theme:checked) { ${DARK} }
}
@media (prefers-color-scheme: dark) {
  :root:has(#theme:checked) { ${LIGHT} }
}
* { margin: 0; padding: 0; box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  font-family: var(--sans);
  font-size: 17px;
  line-height: 1.65;
  color: var(--ink);
  background: var(--bg);
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}
a { color: inherit; text-underline-offset: 3px; }
a:hover { color: var(--orange-text); }
.wrap { width: 100%; max-width: 960px; margin: 0 auto; padding-left: 24px; padding-right: 24px; }

.stripe { height: 6px; background: linear-gradient(90deg, var(--orange), var(--amber)); }
.site-header { background: var(--paper); border-bottom: 1px solid var(--line); }
.site-header .wrap { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding-top: 14px; padding-bottom: 14px; }
.brand { display: inline-flex; align-items: center; gap: 10px; font-weight: 600; font-size: 18px; text-decoration: none; }
.brand svg { width: 28px; height: 28px; flex: none; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.button { display: inline-flex; align-items: center; gap: 8px; min-height: 44px; padding: 0 16px; text-decoration: none; font-weight: 600; font-size: 15px; border: 1px solid var(--frame); }
.button svg { width: 14px; height: 14px; flex: none; }
.button.quiet { font-family: var(--mono); font-weight: 400; font-size: 13px; border-color: var(--line); }
.button.primary, .button.primary:hover { background: var(--orange); color: #17181b; border-color: #17181b; }
.theme-input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.theme { display: none; cursor: pointer; padding: 0 12px; }
@supports selector(:has(*)) { .theme { display: inline-flex; } }
.theme svg { width: 16px; height: 16px; }
.theme .when-dark { display: none; }
.when-light, .when-dark { display: inline-flex; align-items: center; }
@media (prefers-color-scheme: dark) {
  .theme .when-light { display: none; }
  .theme .when-dark { display: inline-flex; }
  :root:has(#theme:checked) .theme .when-light { display: inline-flex; }
  :root:has(#theme:checked) .theme .when-dark { display: none; }
}
@media (prefers-color-scheme: light) {
  :root:has(#theme:checked) .theme .when-light { display: none; }
  :root:has(#theme:checked) .theme .when-dark { display: inline-flex; }
}
:root:has(#theme:focus-visible) .theme { outline: 2px solid var(--orange); outline-offset: 2px; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }

main { flex: 1; padding-top: 40px; padding-bottom: 64px; }
.kicker { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; font-family: var(--mono); font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--stone); }
.badge { border: 1px solid #17181b; background: var(--amber); color: #17181b; padding: 3px 10px; font-weight: 600; }
.dot { opacity: 0.6; }
h1 { margin-top: 14px; font-size: clamp(28px, 3.6vw, 42px); line-height: 1.04; letter-spacing: -0.035em; font-weight: 700; overflow-wrap: anywhere; }
.with { font-size: clamp(28px, 3.6vw, 42px); line-height: 1.04; letter-spacing: -0.035em; font-weight: 700; color: var(--orange); overflow-wrap: anywhere; }

.transcript { margin-top: 36px; --surface: var(--bg); }
.messages { list-style: none; display: flex; flex-direction: column; gap: 6px; }
.transcript > .card + .thread, .transcript > .thread + .card, .transcript > .thread + .thread { margin-top: 14px; }
.message { display: flex; flex-direction: column; min-width: 0; }
.message.speaks { margin-top: 14px; }
.messages > .message:first-child { margin-top: 0; }
.avatar { display: inline-grid; place-items: center; flex: none; width: 24px; height: 24px; border-radius: 50%; font-size: 11.5px; font-weight: 700; line-height: 1; color: #fff; background: var(--tint); }
.sender { display: inline-flex; align-items: center; gap: 6px; font-weight: 600; font-size: 13.5px; overflow-wrap: anywhere; }
.body { max-width: 72ch; font-size: 15px; line-height: 1.55; overflow-wrap: anywhere; }

.participant { align-items: flex-end; }
.participant.speaks { display: grid; grid-template-columns: minmax(0, 1fr) auto; justify-items: end; column-gap: 8px; row-gap: 4px; }
.participant .avatar { grid-column: 2; grid-row: 1; }
.participant .sender { grid-column: 1; grid-row: 1; }
.participant .body { grid-column: 1 / -1; max-width: min(78%, 64ch); padding: 9px 14px; border-radius: 18px 18px 4px 18px; background: var(--chip); background: color-mix(in oklch, var(--tint) 14%, var(--surface)); }
.p1 { --tint: var(--person-1); } .p2 { --tint: var(--person-2); } .p3 { --tint: var(--person-3); }
.p4 { --tint: var(--person-4); } .p5 { --tint: var(--person-5); } .p6 { --tint: var(--person-6); }

.agent { display: grid; grid-template-columns: 28px minmax(0, 1fr); column-gap: 12px; padding-right: 8%; }
.agent .avatar { --tint: var(--orange); width: 28px; height: 28px; color: #17181b; grid-row: 1 / span 2; }
.agent .sender, .agent .body { grid-column: 2; }
.agent .sender { margin-bottom: 2px; color: var(--orange-text); }
.tag { display: inline-block; font-family: var(--mono); font-size: 9.5px; font-weight: 400; letter-spacing: 0.06em; text-transform: uppercase; border: 1px solid #17181b; background: var(--orange); color: #17181b; padding: 0 4px; }

.thread, .card { --surface: var(--paper); background: var(--paper); border-radius: 18px; padding: 2px 24px 22px; }
.card { padding-top: 22px; }
.thread:not([open]) { padding-bottom: 2px; }
.thread > summary { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; list-style: none; cursor: pointer; padding: 12px 0; font-size: 13px; color: var(--stone); }
.thread > summary::-webkit-details-marker { display: none; }
.thread > summary b { color: var(--ink); font-weight: 600; }
.thread > summary:hover { color: var(--ink); }
.first { flex: 1 1 0; min-width: 0; margin-left: 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink); }
.thread[open] .first { display: none; }
.faces { display: inline-flex; align-items: center; margin-left: auto; padding-left: 8px; }
.faces .avatar { width: 22px; height: 22px; font-size: 10px; border: 2px solid var(--paper); margin-left: -7px; }
.faces .avatar:first-child { margin-left: 0; }
.avatar.is-agent { --tint: var(--orange); color: #17181b; }
.faces .more { margin-left: 4px; font-size: 12px; }
.thread[open] > .messages { margin-top: 6px; }
.caret { width: 0; height: 0; margin-left: 2px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid currentColor; transform: rotate(-90deg); transition: transform 0.12s; }
.thread[open] .caret { transform: none; }
.note { margin-top: 32px; padding-top: 14px; border-top: 1px solid var(--line); font-family: var(--mono); font-size: 12px; color: var(--stone); }

.body > :first-child, .body .rendered > :first-child { margin-top: 0; }
.rendered { animation: rendered-in 220ms ease-out; }
@keyframes rendered-in { from { opacity: 0.35; } to { opacity: 1; } }
@media (prefers-reduced-motion: reduce) { .rendered { animation: none; } }
.body p, .body ul, .body ol, .body pre, .body blockquote, .body table, .body hr { margin-top: 8px; }
.body p, .body li { white-space: pre-line; }
.body p.plain { white-space: pre-wrap; }
.body h1, .body h2, .body h3, .body h4, .body h5, .body h6 { font-size: 1em; line-height: 1.4; letter-spacing: 0; font-weight: 700; margin-top: 18px; color: var(--ink); }
.body h1, .body h2 { font-size: 1.15em; }
.body ul, .body ol { padding-left: 22px; list-style: revert; }
.body li + li { margin-top: 4px; }
.body li > p { margin-top: 0; }
.body a { color: var(--orange-text); text-decoration: underline; }
.body blockquote { border-left: 3px solid var(--chip-line); padding-left: 14px; color: var(--stone); }
.body hr { border: 0; border-top: 1px solid var(--line); }
.body code { font-family: var(--mono); font-size: 0.85em; background: var(--chip); border: 1px solid var(--chip-line); padding: 0 4px; }
.body pre { background: var(--code-bg); color: var(--code-ink); padding: 16px 18px; overflow-x: auto; white-space: pre; }
.body pre code { background: none; border: 0; padding: 0; font-size: 12.5px; line-height: 1.65; color: inherit; white-space: pre; }
.body table { border-collapse: collapse; display: block; overflow-x: auto; font-size: 15px; }
.body th, .body td { border: 1px solid var(--line); padding: 6px 12px; text-align: left; }
.body th { background: var(--chip); font-weight: 600; }
.body .align-center { text-align: center; }
.body .align-right { text-align: right; }
.body .contains-task-list { list-style: none; padding-left: 4px; }
.body input[type="checkbox"] { margin-right: 8px; vertical-align: middle; accent-color: var(--orange); }
.image-alt { color: var(--stone); font-style: italic; }

.hljs-keyword, .hljs-selector-tag, .hljs-literal, .hljs-doctag, .hljs-section { color: var(--hl-keyword); }
.hljs-string, .hljs-regexp, .hljs-template-tag, .hljs-symbol, .hljs-bullet, .hljs-quote { color: var(--hl-string); }
.hljs-number, .hljs-variable.constant_ { color: var(--hl-number); }
.hljs-comment { color: var(--hl-comment); font-style: italic; }
.hljs-title, .hljs-title.function_, .hljs-name, .hljs-selector-id, .hljs-selector-class { color: var(--hl-title); }
.hljs-type, .hljs-built_in, .hljs-title.class_ { color: var(--hl-type); }
.hljs-attr, .hljs-attribute, .hljs-property, .hljs-params, .hljs-template-variable { color: var(--hl-attr); }
.hljs-meta, .hljs-meta .hljs-keyword, .hljs-subst, .hljs-operator { color: var(--hl-meta); }
.hljs-addition { background: var(--hl-add-bg); }
.hljs-deletion { background: var(--hl-del-bg); }
.hljs-emphasis { font-style: italic; }
.hljs-strong { font-weight: 700; }

.cta-band { background: var(--band); color: var(--band-ink); }
.cta-band .wrap { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 28px; padding-top: 56px; padding-bottom: 56px; }
.cta-band h2 { font-size: clamp(28px, 3vw, 38px); line-height: 1.08; letter-spacing: -0.03em; font-weight: 700; max-width: 560px; }
.cta-band h2 span { color: var(--orange); }
.cta-band p { margin-top: 10px; font-size: 16px; line-height: 1.5; color: var(--band-dim); }
.cta-band .button.primary { min-height: 48px; padding: 0 24px; font-size: 16px; border-color: #f5f5f3; box-shadow: 5px 5px 0 #f5f5f3; }

.cta-band h2 span { display: block; }

.unavailable { padding-top: 72px; padding-bottom: 96px; }
.panel { margin-top: 36px; margin-right: 10px; max-width: 640px; padding: 24px 28px; background: var(--paper); border: 1px solid var(--frame); box-shadow: 10px 10px 0 var(--orange); }
.panel h2 { font-family: var(--mono); font-size: 12px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--stone); }
.panel ul { list-style: none; margin-top: 12px; }
.panel li { position: relative; padding: 8px 0 8px 22px; font-size: 16px; line-height: 1.45; }
.panel li + li { border-top: 1px solid var(--rule); }
.panel li::before { content: ""; position: absolute; left: 0; top: 16px; width: 8px; height: 8px; background: var(--orange); }
.panel p { font-size: 16px; line-height: 1.5; }
.panel .hint { margin-top: 16px; font-size: 14px; color: var(--stone); }

@media (max-width: 640px) {
  main { padding-top: 32px; padding-bottom: 48px; }
  .transcript { margin-top: 28px; }
  .thread, .card { padding: 2px 14px 16px; border-radius: 16px; }
  .card { padding-top: 16px; }
  .first { order: 5; flex-basis: 100%; margin-left: 0; }
  .participant .body { max-width: 88%; }
  .agent { grid-template-columns: 24px minmax(0, 1fr); column-gap: 10px; padding-right: 0; }
  .agent .avatar { width: 24px; height: 24px; }
  .panel { margin-top: 28px; padding: 18px 18px; box-shadow: 6px 6px 0 var(--orange); margin-right: 6px; }
}

@media print {
  body { background: #fff; }
  .stripe, .actions, .cta-band { display: none; }
  :root { ${LIGHT} }
  .body pre { white-space: pre-wrap; }
}
`;
