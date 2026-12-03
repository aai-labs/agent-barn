import { createHash } from "node:crypto";

import type { ReactNode } from "react";

import type { PublicSharedTranscript } from "./schemas";
import { TRANSCRIPT_STYLES } from "./transcript-styles";
import { TranscriptMarkdown } from "./transcript-markdown";
import { formatShareDate, platformLabel } from "./utils";

/**
 * The Share Link page is one standalone HTML document with its styles inline and no
 * script, like pi's session export but rendered on the server. The same document is
 * served for reading and as a download, so a saved copy reads the same offline.
 */

const STYLE_HASH = `'sha256-${createHash("sha256").update(TRANSCRIPT_STYLES).digest("base64")}'`;

/** Nothing runs, nothing loads from anywhere, and the page can't be framed or submit forms. */
const POLICY_DIRECTIVES = [
  "default-src 'none'",
  `style-src ${STYLE_HASH}`,
  "img-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
];

export type TranscriptVariant = "page" | "download";

interface DocumentOptions {
  /** The dashboard origin, for the unfurl image and a downloaded copy's links. */
  origin: string;
  token: string;
  variant: TranscriptVariant;
}

export function transcriptDocument(transcript: PublicSharedTranscript, { origin, token, variant }: DocumentOptions) {
  const description = `A conversation with ${transcript.agent_name}, shared from Agent Barn.`;
  const cardUrl = `${origin}/s/card`;
  // A downloaded copy has no origin of its own, so its links are absolute.
  const home = variant === "download" ? origin : "";
  return render(
    <Shell
      title={`${transcript.title} · Agent Barn`}
      meta={
        <>
          <meta name="description" content={description} />
          <meta property="og:type" content="article" />
          <meta property="og:site_name" content="Agent Barn" />
          <meta property="og:title" content={transcript.title} />
          <meta property="og:description" content={description} />
          <meta property="og:image" content={cardUrl} />
          <meta property="og:image:width" content="1200" />
          <meta property="og:image:height" content="630" />
          <meta property="og:image:alt" content="A conversation shared from Agent Barn" />
          <meta name="twitter:card" content="summary_large_image" />
          <meta name="twitter:title" content={transcript.title} />
          <meta name="twitter:description" content={description} />
          <meta name="twitter:image" content={cardUrl} />
        </>
      }
    >
      <main>
        <header className="transcript-header">
          <div className="meta-row">
            <span className="badge">{platformLabel(transcript.platform_key)}</span>
            <span>Shared {formatShareDate(transcript.shared_at)}</span>
            <span>{transcript.messages.length} messages</span>
            {variant === "page" && (
              <a className="download" href={`/s/${token}/download`} rel="nofollow" download>
                Download HTML
              </a>
            )}
          </div>
          <h1>{transcript.title}</h1>
          <p className="subtitle">
            A conversation with <strong>{transcript.agent_name}</strong>
          </p>
        </header>

        <ol className="messages" aria-label="Messages">
          {transcript.messages.map((message, index) => (
            <li key={index} className={message.from_agent ? "message agent" : "message participant"}>
              <div className="sender">{message.sender_label}</div>
              <div className="body">
                <TranscriptMarkdown content={message.content} />
              </div>
            </li>
          ))}
        </ol>
      </main>

      <footer>
        <p>
          Built on <a href={`${home}/`}>Agent Barn</a>
        </p>
        {transcript.show_signup_cta && (
          <p>
            <a className="cta" href={`${home}/signup`}>
              Create your own agent — sign up free
            </a>
          </p>
        )}
      </footer>
    </Shell>,
  );
}

/** One page for every unknown, revoked or hidden link, so none can be told apart. */
export function unavailableDocument(busy: boolean) {
  return render(
    <Shell title="Shared chat · Agent Barn">
      <main className="unavailable">
        <h1>{busy ? "This page is busy" : "Shared chat not found"}</h1>
        <p>
          {busy
            ? "Too many people are reading it right now. Try again in a moment."
            : "The link may be mistyped, or the chat is no longer shared."}
        </p>
      </main>
    </Shell>,
  );
}

/** Response headers for every Share Link document. */
export function transcriptHeaders(extra: Record<string, string> = {}): Headers {
  return new Headers({
    "Content-Type": "text/html; charset=utf-8",
    "Content-Security-Policy": [...POLICY_DIRECTIVES, "frame-ancestors 'none'"].join("; "),
    "X-Robots-Tag": "noindex, nofollow",
    // The token is the whole credential: never send it to a site a link points to.
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
    ...extra,
  });
}

/** A filename built from the title: ASCII only, so it needs no header encoding. */
export function downloadFilename(title: string): string {
  const slug = title
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60)
    .replace(/-+$/, "");
  return `agent-barn-chat-${slug || "transcript"}.html`;
}

function Shell({ title, meta, children }: { title: string; meta?: ReactNode; children: ReactNode }) {
  return (
    <html lang="en">
      {/* A whole document returned by a Route Handler, not a Next page: next/head does not apply. */}
      {/* eslint-disable-next-line @next/next/no-head-element */}
      <head>
        <meta charSet="utf-8" />
        {/* Repeated in the document so a downloaded copy keeps the same policy offline. */}
        <meta httpEquiv="Content-Security-Policy" content={POLICY_DIRECTIVES.join("; ")} />
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <meta name="robots" content="noindex, nofollow" />
        <meta name="referrer" content="no-referrer" />
        <meta name="color-scheme" content="light dark" />
        <title>{title}</title>
        {meta}
        <style dangerouslySetInnerHTML={{ __html: TRANSCRIPT_STYLES }} />
      </head>
      <body>{children}</body>
    </html>
  );
}

async function render(element: ReactNode): Promise<string> {
  // Next refuses a static react-dom/server import anywhere in the App Router graph, Route
  // Handlers included; loading it on demand is the supported way to render a whole document.
  const { renderToStaticMarkup } = await import("react-dom/server");
  return `<!doctype html>${renderToStaticMarkup(element)}`;
}
