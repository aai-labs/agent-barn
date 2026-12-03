import Markdown, { type Components } from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

/**
 * Renders one copied message's markdown for the public Share Link document.
 *
 * The text was written outside the Organization (by a participant or the Agent's model),
 * so it is treated as hostile: raw HTML is shown as text, never parsed; images become
 * their alt text, so nothing loads from another origin; links keep only http, https and
 * mailto targets and carry rel="nofollow noopener noreferrer". Code blocks are highlighted
 * on the server, so the document needs no script.
 */
export function TranscriptMarkdown({ content }: { content: string }) {
  return (
    <Markdown
      remarkPlugins={[remarkGfm, remarkHtmlAsText]}
      rehypePlugins={[[rehypeHighlight, { detect: true }]]}
      urlTransform={safeUrl}
      components={COMPONENTS}
    >
      {content}
    </Markdown>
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
