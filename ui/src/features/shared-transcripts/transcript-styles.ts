/**
 * Inline styles for the standalone Share Link document, modelled on pi's session export:
 * a dense monospace column, participants in tinted blocks, the Agent unboxed, headings
 * at body size. Allowed by its hash in the Content Security Policy, so it must stay a
 * constant string.
 */
export const TRANSCRIPT_STYLES = `
:root {
  --bg: #fbfaf8;
  --panel: #f2f0ec;
  --ink: #1f1d1a;
  --ink-2: #4a463f;
  --dim: #8a847a;
  --line: #e2ded6;
  --accent: #2d6a4f;
  --link: #1d5fa8;
  --code-bg: #f2f0ec;
  --hl-keyword: #a626a4;
  --hl-string: #2f7d32;
  --hl-number: #b35c00;
  --hl-comment: #8a847a;
  --hl-title: #1d5fa8;
  --hl-type: #9a6700;
  --hl-attr: #b35c00;
  --hl-meta: #6b6459;
  --hl-add-bg: #e6f4ea;
  --hl-del-bg: #fbe9e9;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #161514;
    --panel: #22201e;
    --ink: #e8e4dc;
    --ink-2: #c2bcb1;
    --dim: #8a847a;
    --line: #33302c;
    --accent: #7bc59a;
    --link: #8ab8f0;
    --code-bg: #1d1c1a;
    --hl-keyword: #d19ae8;
    --hl-string: #9ccc8a;
    --hl-number: #e8a866;
    --hl-comment: #7d776d;
    --hl-title: #8ab8f0;
    --hl-type: #e6c07b;
    --hl-attr: #e8a866;
    --hl-meta: #a39d92;
    --hl-add-bg: #1f3325;
    --hl-del-bg: #3a2222;
  }
}
* { margin: 0; padding: 0; box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  font-family: ui-monospace, "SF Mono", "Cascadia Code", "Source Code Pro", Menlo, Consolas, "DejaVu Sans Mono", monospace;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink);
  background: var(--bg);
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}
main { width: 100%; max-width: 860px; margin: 0 auto; padding: 40px 16px 56px; flex: 1; }
a { color: var(--link); text-underline-offset: 2px; }

.transcript-header { border-bottom: 1px solid var(--line); padding-bottom: 20px; margin-bottom: 24px; }
.meta-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; color: var(--dim); font-size: 12px; margin-bottom: 12px; }
.badge { border: 1px solid var(--line); background: var(--panel); color: var(--ink-2); border-radius: 4px; padding: 0 8px; }
.download { margin-left: auto; color: var(--ink-2); }
h1 { font-size: 18px; line-height: 1.4; font-weight: 700; overflow-wrap: anywhere; }
.subtitle { color: var(--dim); margin-top: 4px; }
.subtitle strong { color: var(--ink-2); font-weight: 600; }

.messages { list-style: none; display: flex; flex-direction: column; gap: 20px; }
.sender { font-size: 11px; color: var(--dim); margin-bottom: 4px; }
.agent .sender { color: var(--accent); }
.participant .body { background: var(--panel); border-radius: 4px; padding: 12px 14px; }
.body { overflow-wrap: anywhere; }

.body > :first-child { margin-top: 0; }
.body p, .body ul, .body ol, .body pre, .body blockquote, .body table, .body hr { margin-top: 10px; }
.body p, .body li { white-space: pre-line; }
.body h1, .body h2, .body h3, .body h4, .body h5, .body h6 { font-size: 1em; font-weight: 700; margin-top: 14px; color: var(--ink); }
.body ul, .body ol { padding-left: 22px; }
.body li + li { margin-top: 2px; }
.body li > p { margin-top: 0; }
.body blockquote { border-left: 3px solid var(--line); padding-left: 12px; color: var(--ink-2); }
.body hr { border: 0; border-top: 1px solid var(--line); }
.body code { background: var(--code-bg); border: 1px solid var(--line); border-radius: 3px; padding: 0 4px; font-size: 0.95em; }
.body pre { background: var(--code-bg); border: 1px solid var(--line); border-radius: 4px; padding: 10px 12px; overflow-x: auto; white-space: pre; }
.body pre code { background: none; border: 0; padding: 0; font-size: 12px; white-space: pre; }
.body table { border-collapse: collapse; display: block; overflow-x: auto; }
.body th, .body td { border: 1px solid var(--line); padding: 4px 10px; text-align: left; }
.body th { background: var(--panel); font-weight: 700; }
.body .contains-task-list { list-style: none; padding-left: 4px; }
.body input[type="checkbox"] { margin-right: 6px; vertical-align: middle; }
.image-alt { color: var(--dim); font-style: italic; }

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

footer { border-top: 1px solid var(--line); padding: 20px 16px 28px; text-align: center; color: var(--dim); font-size: 12px; }
footer p + p { margin-top: 6px; }
footer a { color: var(--ink-2); }
footer .cta { color: var(--ink); font-weight: 700; }

.unavailable { display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; min-height: 80vh; }
.unavailable p { color: var(--dim); margin-top: 8px; max-width: 36ch; }

@media print {
  .download { display: none; }
  .body pre { white-space: pre-wrap; }
}
`;
