// Kept apart from transcript-markdown.tsx, so deciding whether to render a message
// doesn't load the markdown renderer with the page.

/** Over this many characters, a message is shown as plain text. */
const MAX_MARKDOWN_CHARACTERS = 32_000;
/** Over this many `|`, a message is plain text too: a table's cost grows with its square. */
const MAX_MARKDOWN_PIPES = 2_000;
/**
 * Over this many table cells, plain text as well. A table row needs no `|` of its own and
 * is padded to the header's width, so a wide header over many short lines makes millions
 * of cells out of a message that passes the limits above.
 */
const MAX_TABLE_CELLS = 5_000;
/** A line opening more than 100 quotes or list items: nested that deep, rendering takes long and then overflows the stack. */
const DEEP_NESTING = /^(?:[ \t]*(?:>|[-*+]|\d{1,9}[.)])){101}/m;

/**
 * Whether a message is worth rendering as markdown in the reader's browser. A hostile
 * message can take minutes (a 400-row table) or overflow the stack (thousands of nested
 * quotes), so one too long, too wide or too deep is shown as written.
 */
export function markdownIsCheap(content: string): boolean {
  return (
    content.length <= MAX_MARKDOWN_CHARACTERS &&
    content.split("|").length - 1 <= MAX_MARKDOWN_PIPES &&
    !DEEP_NESTING.test(content) &&
    mostTableCells(content) <= MAX_TABLE_CELLS
  );
}

/** An upper bound on the cells a message can draw: its widest line's columns on every line. */
function mostTableCells(content: string): number {
  if (!content.includes("|")) return 0;
  const lines = content.split("\n");
  let widest = 0;
  for (const line of lines) widest = Math.max(widest, line.split("|").length);
  return widest * lines.length;
}
