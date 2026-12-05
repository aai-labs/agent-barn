import Markdown, { type Components } from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

/**
 * Renders one copied message's markdown for the public Share Link document.
 *
 * The text was written outside the Organization (by a participant or the Agent's model),
 * so it is treated as hostile: raw HTML is shown as text, never parsed; images become
 * their alt text, so nothing loads from another origin; links keep only http, https and
 * mailto targets and carry rel="nofollow noopener noreferrer".
 *
 * It runs in the reader's browser, so highlighting stays cheap: only blocks that name
 * their language, and only up to MAX_HIGHLIGHTED_CHARACTERS. Guessing a language, or
 * highlighting one huge block, can take seconds.
 */
export function TranscriptMarkdown({ content }: { content: string }) {
  return (
    <Markdown
      remarkPlugins={[remarkGfm, remarkHtmlAsText]}
      rehypePlugins={[rehypeTrimListItems, rehypeAlignAsClass, rehypeSkipLongCode, [rehypeHighlight, { detect: false }]]}
      urlTransform={safeUrl}
      components={COMPONENTS}
    >
      {content}
    </Markdown>
  );
}

/** Over this many characters, a message is shown as plain text. */
const MAX_MARKDOWN_CHARACTERS = 32_000;
/** Over this many `|`, a message is plain text too: a table's cost grows with its square. */
const MAX_MARKDOWN_PIPES = 2_000;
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
    !DEEP_NESTING.test(content)
  );
}

const SAFE_SCHEME = /^(https?|mailto):/i;

/** Keep absolute http(s) and mailto URLs; drop everything else, relative URLs included. */
export function safeUrl(value: string): string {
  // Browsers ignore C0 controls and whitespace inside a scheme, so strip them before checking.
  const url = value.replace(/[\u0000- \u007f]/g, "");
  return SAFE_SCHEME.test(url) ? url : "";
}

const COMPONENTS: Components = {
  a({ href, children }) {
    if (!href) return <span>{children}</span>;
    return (
      <a href={href} rel="nofollow noopener noreferrer" target="_blank">
        {children}
      </a>
    );
  },
  img({ alt }) {
    return alt ? <span className="image-alt">[image: {alt}]</span> : null;
  },
};

export const MAX_HIGHLIGHTED_CHARACTERS = 20_000;

type HastNode = {
  type: string;
  tagName?: string;
  value?: string;
  properties?: { className?: string[] | string; align?: unknown };
  children?: HastNode[];
};

/** Marks code blocks longer than MAX_HIGHLIGHTED_CHARACTERS `no-highlight`, which rehype-highlight skips. */
function rehypeSkipLongCode() {
  const length = (node: HastNode): number =>
    node.type === "text" ? (node.value?.length ?? 0) : (node.children ?? []).reduce((sum, child) => sum + length(child), 0);
  return (tree: HastNode) => {
    const visit = (node: HastNode, parent: HastNode | null) => {
      if (node.tagName === "code" && parent?.tagName === "pre" && length(node) > MAX_HIGHLIGHTED_CHARACTERS) {
        const current = node.properties?.className;
        const classes = Array.isArray(current) ? current : current ? [current] : [];
        node.properties = { ...node.properties, className: [...classes, "no-highlight"] };
      }
      node.children?.forEach((child) => visit(child, node));
    };
    visit(tree, null);
  };
}

const BLOCK_TAGS = new Set(["p", "ul", "ol", "pre", "blockquote", "table", "hr", "h1", "h2", "h3", "h4", "h5", "h6"]);

/**
 * Drops the line breaks the markdown leaves between a list's items and between a list item's
 * blocks (`<li>\n<p>…</p>\n<ul>\n<li>`). List items keep line breaks (`white-space: pre-line`,
 * inherited by a nested list), so each of those would show as an empty line. A break between
 * two pieces of text in an item stays: the writer meant it.
 */
function rehypeTrimListItems() {
  const isBlock = (node: HastNode | undefined) => node === undefined || BLOCK_TAGS.has(node.tagName ?? "");
  return (tree: HastNode) => {
    const visit = (node: HastNode) => {
      if ((node.tagName === "ul" || node.tagName === "ol") && node.children) {
        node.children = node.children.filter((child) => !(child.type === "text" && !child.value?.trim()));
      }
      if (node.tagName === "li" && node.children) {
        const children = node.children;
        node.children = children.filter(
          (child, index) =>
            !(child.type === "text" && !child.value?.trim() && (isBlock(children[index - 1]) || isBlock(children[index + 1]))),
        );
      }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

/**
 * Moves a table column's alignment from `align` to an `align-*` class. Left as `align`,
 * react-markdown writes it as an inline style, which the page's style-src blocks.
 */
function rehypeAlignAsClass() {
  return (tree: HastNode) => {
    const visit = (node: HastNode) => {
      const align = node.properties?.align;
      if ((node.tagName === "th" || node.tagName === "td") && node.properties && align !== undefined) {
        const rest = { ...node.properties };
        delete rest.align;
        const current = rest.className;
        const classes = Array.isArray(current) ? current : current ? [current] : [];
        const known = align === "left" || align === "center" || align === "right";
        node.properties = known ? { ...rest, className: [...classes, `align-${align}`] } : rest;
      }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

type MdastNode = { type: string; value?: string; children?: MdastNode[] };

const BLOCK_CONTAINERS = new Set(["root", "blockquote", "listItem", "footnoteDefinition"]);

/**
 * Turns raw HTML in the markdown into plain text, so it shows verbatim and is never parsed.
 * A block of HTML becomes a paragraph, so it keeps its line breaks like any other text.
 */
function remarkHtmlAsText() {
  return (tree: MdastNode) => {
    const visit = (node: MdastNode) => {
      node.children = node.children?.map((child) => {
        if (child.type !== "html") return child;
        const text = { type: "text", value: child.value ?? "" };
        return BLOCK_CONTAINERS.has(node.type) ? { type: "paragraph", children: [text] } : text;
      });
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}
