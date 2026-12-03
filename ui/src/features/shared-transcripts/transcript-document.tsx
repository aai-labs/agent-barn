import { createHash } from "node:crypto";

import type { ReactNode } from "react";

import type { PublicSharedTranscript } from "./schemas";
import { TRANSCRIPT_STYLES } from "./transcript-styles";
import { TranscriptMarkdown } from "./transcript-markdown";
import { formatShareDate, platformLabel } from "./utils";

/**
 * The Share Link page is one standalone HTML document with its styles inline and no
 * script, like pi's session export but rendered on the server, in the agentbarn.dev look. The same document is
 * served for reading and as a download, so a saved copy reads the same offline.
 */

const STYLE_HASH = `'sha256-${createHash("sha256").update(TRANSCRIPT_STYLES).digest("base64")}'`;

/** Nothing runs, only our own fonts load, and the page can't be framed or submit forms. */
const POLICY_DIRECTIVES = [
  "default-src 'none'",
  `style-src ${STYLE_HASH}`,
  "font-src 'self'",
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
      <SiteHeader home={home}>
        {variant === "page" && (
          <a className="button quiet" href={`/s/${token}/download`} rel="nofollow" download>
            <DownloadIcon />
            Download HTML
          </a>
        )}
        {transcript.show_signup_cta && (
          <a className="button primary" href={`${home}/signup`}>
            Get started
          </a>
        )}
      </SiteHeader>

      <main className="wrap">
        <header>
          <div className="kicker">
            <span className="badge">Shared chat</span>
            <span>{platformLabel(transcript.platform_key)}</span>
            <span className="dot" aria-hidden="true">
              ·
            </span>
            <span>{transcript.messages.length} messages</span>
            <span className="dot" aria-hidden="true">
              ·
            </span>
            <span>{formatShareDate(transcript.shared_at)}</span>
          </div>
          <h1>{transcript.title}</h1>
          <p className="with">with {transcript.agent_name}</p>
        </header>

        <article className="transcript" aria-label="Conversation">
          <ol className="messages">
            {transcript.messages.map((message, index) => (
              <li key={index} className={message.from_agent ? "message agent" : "message participant"}>
                <span className="index" aria-hidden="true">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <div>
                  <div className="sender">
                    {message.sender_label}
                    {message.from_agent && <span className="tag">Agent</span>}
                  </div>
                  <div className="body">
                    <TranscriptMarkdown content={message.content} />
                  </div>
                </div>
              </li>
            ))}
          </ol>
          <p className="note">A copy taken when it was shared. Later messages in the chat are not included.</p>
        </article>
      </main>

      {transcript.show_signup_cta && (
        <section className="cta-band" aria-label="Agent Barn">
          <div className="wrap">
            <div>
              <h2>
                Run your AI agents <span>from one place.</span>
              </h2>
              <p>{transcript.agent_name} runs on Agent Barn. Build your own and connect it to chat, email and Slack.</p>
            </div>
            <a className="button primary" href={`${home}/signup`}>
              Get started
            </a>
          </div>
        </section>
      )}

      <footer className="site-footer">
        <div className="wrap">
          Built on <a href={`${home}/`}>Agent Barn</a>
        </div>
      </footer>
    </Shell>,
  );
}

/** One page for every unknown, revoked or hidden link, so none can be told apart. */
export function unavailableDocument(busy: boolean) {
  return render(
    <Shell title="Shared chat · Agent Barn">
      <SiteHeader home="" />
      <main className="wrap unavailable">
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

function SiteHeader({ home, children }: { home: string; children?: ReactNode }) {
  return (
    <>
      <div className="stripe" />
      <header className="site-header">
        <div className="wrap">
          <a className="brand" href={`${home}/`}>
            <BarnMark />
            <span>Agent Barn</span>
          </a>
          {children && <nav className="actions">{children}</nav>}
        </div>
      </header>
    </>
  );
}

/** The agentbarn.dev pixel barn, drawn inline: the page's policy loads no images. */
function BarnMark() {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" shapeRendering="crispEdges">
      <path
        fill="#ee5a1c"
        fillRule="evenodd"
        d="M10 2h11v4h4v4h3v18H2V10h4V6h4zM10 17v4h15v-4zM10 25v3h15v-3z"
      />
    </svg>
  );
}

function DownloadIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="square" aria-hidden="true">
      <path d="M12 3v12M6 10l6 6 6-6M4 21h16" />
    </svg>
  );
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
