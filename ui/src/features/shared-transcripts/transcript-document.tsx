import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";

import type { ReactNode } from "react";

import type { PublicSharedTranscript } from "./schemas";

type TranscriptMessage = PublicSharedTranscript["messages"][number];

/** Agent Barn's landing page: the barn mark leads readers there, not into this installation. */
const AGENT_BARN_SITE = "https://agentbarn.dev";
import { fontFaces, TRANSCRIPT_FONTS, TRANSCRIPT_STYLES } from "./transcript-styles";
import { TranscriptMarkdown } from "./transcript-markdown";
import { formatShareDate, platformLabel } from "./utils";

/**
 * The Share Link page is one standalone HTML document with its styles inline and no
 * script, like pi's session export but rendered on the server, in the agentbarn.dev look. The same document is
 * served for reading and as a download, so a saved copy reads the same offline.
 */

interface Stylesheet {
  css: string;
  /** The Content Security Policy that allows exactly this stylesheet and its fonts. */
  policy: string[];
}

/** Nothing runs, only the stylesheet's fonts load, and the page can't be framed or submit forms. */
function stylesheet(css: string, fontSrc: string): Stylesheet {
  const hash = createHash("sha256").update(css).digest("base64");
  return {
    css,
    policy: [
      "default-src 'none'",
      `style-src 'sha256-${hash}'`,
      `font-src ${fontSrc}`,
      "img-src 'none'",
      "base-uri 'none'",
      "form-action 'none'",
    ],
  };
}

/** The page links the fonts from its own origin. */
const PAGE_STYLESHEET = stylesheet(fontFaces((font) => `/fonts/share/${font.file}`) + TRANSCRIPT_STYLES, "'self'");

let downloadStylesheet: Promise<Stylesheet> | undefined;

/**
 * A downloaded copy has no origin to load fonts from, so it carries them as data URIs
 * (about 140 KB). Read once per process from `public/`, which the image ships beside the
 * server. If they can't be read, the copy falls back to system fonts rather than failing.
 */
function loadDownloadStylesheet(): Promise<Stylesheet> {
  downloadStylesheet ??= Promise.all(
    TRANSCRIPT_FONTS.map(async (font) => {
      const bytes = await readFile(path.join(process.cwd(), "public", "fonts", "share", font.file));
      return [font.file, bytes.toString("base64")] as const;
    }),
  ).then(
    (entries) => {
      const embedded = new Map<string, string>(entries);
      const faces = fontFaces((font) => `data:font/woff2;base64,${embedded.get(font.file)}`);
      return stylesheet(faces + TRANSCRIPT_STYLES, "data:");
    },
    (error: unknown) => {
      console.error("Shared transcript fonts could not be read; downloads use system fonts.", error);
      downloadStylesheet = undefined;
      return stylesheet(TRANSCRIPT_STYLES, "'none'");
    },
  );
  return downloadStylesheet;
}

export type TranscriptVariant = "page" | "download";

interface DocumentOptions {
  /** The dashboard origin, for the unfurl image and a downloaded copy's links. */
  origin: string;
  token: string;
  variant: TranscriptVariant;
}

/** The document and the policy it needs, which differs between the page and a download. */
export async function transcriptDocument(
  transcript: PublicSharedTranscript,
  { origin, token, variant }: DocumentOptions,
): Promise<{ html: string; policy: string[] }> {
  const styles = variant === "download" ? await loadDownloadStylesheet() : PAGE_STYLESHEET;
  const description = `A conversation with ${transcript.agent_name}, shared from Agent Barn.`;
  const cardUrl = `${origin}/s/card`;
  const people = tintsByPerson(transcript.messages);
  // A downloaded copy has no origin of its own, so its links are absolute.
  const home = variant === "download" ? origin : "";
  const html = await render(
    <Shell
      styles={styles}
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
      <SiteHeader>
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
          {groupByThread(transcript.messages).map((group) =>
            group.thread === null ? (
              // Outside a thread (all of a Web Chat share) there is nothing to fold or name.
              <div key={group.start} className="card">
                <Messages messages={group.messages} people={people} />
              </div>
            ) : (
              <details key={group.start} className="thread" open>
                <ThreadSummary messages={group.messages} people={people} />
                <Messages messages={group.messages} people={people} />
              </details>
            ),
          )}
          <p className="note">A copy taken when it was shared. Later messages in the chat are not included.</p>
        </article>
      </main>

      {/* Sign up here when this installation lets people; otherwise learn about Agent Barn. */}
      <CtaBand href={transcript.show_signup_cta ? `${home}/signup` : AGENT_BARN_SITE} />
    </Shell>,
  );
  return { html, policy: styles.policy };
}

/** Why a Share Link page shows no chat. */
export type Unavailable = "not-found" | "busy" | "down";

const UNAVAILABLE: Record<Unavailable, { status: string; title: string; heading: string; lede: string; panel: string }> = {
  "not-found": {
    status: "404",
    title: "Not found",
    heading: "Shared chat not found",
    lede: "This link doesn't open a chat.",
    panel: "Why the link doesn't open",
  },
  busy: {
    status: "429",
    title: "Busy",
    heading: "This page is busy",
    lede: "Try again in a moment.",
    panel: "Why the page is busy",
  },
  down: {
    status: "503",
    title: "Unavailable",
    heading: "This chat can't be shown right now",
    lede: "Try again in a moment.",
    panel: "Why the chat can't be shown",
  },
};

/**
 * The page for a link that doesn't open: one page for every reason (unknown, revoked,
 * taken down, Agent deleted), so it never tells a reader which it was. No transcript was
 * read, so the band can't know whether this installation takes sign-ups: it goes to
 * agentbarn.dev.
 */
export function unavailableDocument(reason: Unavailable) {
  const copy = UNAVAILABLE[reason];
  return render(
    <Shell styles={PAGE_STYLESHEET} title={`${copy.title} · Agent Barn`}>
      <SiteHeader />
      <main className="wrap unavailable">
        <header>
          <div className="kicker">
            <span className="badge">{copy.status}</span>
            <span>Shared chat</span>
          </div>
          <h1>{copy.heading}</h1>
          <p className="with">{copy.lede}</p>
        </header>
        <section className="panel" aria-label={copy.panel}>
          {reason === "busy" ? (
            <p>Too many people are reading this chat right now. Reload the page in a few seconds.</p>
          ) : reason === "down" ? (
            <p>{"Agent Barn couldn't load this chat. The link still works: reload the page in a little while."}</p>
          ) : (
            <>
              <h2>Why a link stops working</h2>
              <ul aria-label="Why a link stops working">
                <li>The link was mistyped or cut short.</li>
                <li>The person who shared it revoked it.</li>
                <li>It was taken down.</li>
                <li>The Agent it came from was deleted.</li>
              </ul>
              <p className="hint">If someone sent it to you, ask them for a new link.</p>
            </>
          )}
        </section>
      </main>
      <CtaBand href={AGENT_BARN_SITE} />
    </Shell>,
  );
}

/** Closes every Share Link page: what Agent Barn is, and where to start. */
function CtaBand({ href }: { href: string }) {
  return (
    <section className="cta-band" aria-label="Agent Barn">
      <div className="wrap">
        <div>
          <h2>
            Run your AI agents <span>from one place.</span>
          </h2>
          <p>Agent Barn hosts, connects and watches your agents across chat, email and Slack.</p>
        </div>
        <a className="button primary" href={href}>
          Get started
        </a>
      </div>
    </section>
  );
}

/** Response headers for every Share Link document; `policy` comes with the document. */
export function transcriptHeaders(
  extra: Record<string, string> = {},
  policy: string[] = PAGE_STYLESHEET.policy,
): Headers {
  return new Headers({
    "Content-Type": "text/html; charset=utf-8",
    "Content-Security-Policy": [...policy, "frame-ancestors 'none'"].join("; "),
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

function SiteHeader({ children }: { children?: ReactNode }) {
  return (
    <>
      <div className="stripe" />
      <header className="site-header">
        <div className="wrap">
          <a className="brand" href={AGENT_BARN_SITE}>
            <BarnMark />
            <span>Agent Barn</span>
          </a>
          <nav className="actions">
            {children}
            <ThemeSwitch />
          </nav>
        </div>
      </header>
    </>
  );
}

/**
 * Switches to the theme the system didn't choose. A checkbox and CSS :has() do it, since
 * the page runs no script; the name says which way it switches, so it reads right either way.
 */
function ThemeSwitch() {
  return (
    <>
      <input type="checkbox" id="theme" className="theme-input" />
      <label htmlFor="theme" className="theme button quiet" title="Switch theme">
        <span className="when-light">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z" />
          </svg>
          <span className="sr-only">Switch to dark theme</span>
        </span>
        <span className="when-dark">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <circle cx="12" cy="12" r="4" />
            <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
          </svg>
          <span className="sr-only">Switch to light theme</span>
        </span>
      </label>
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

function Shell({
  styles,
  title,
  meta,
  children,
}: {
  styles: Stylesheet;
  title: string;
  meta?: ReactNode;
  children: ReactNode;
}) {
  return (
    <html lang="en">
      {/* A whole document returned by a Route Handler, not a Next page: next/head does not apply. */}
      {/* eslint-disable-next-line @next/next/no-head-element */}
      <head>
        <meta charSet="utf-8" />
        {/* Repeated in the document so a downloaded copy keeps the same policy offline. */}
        <meta httpEquiv="Content-Security-Policy" content={styles.policy.join("; ")} />
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <meta name="robots" content="noindex, nofollow" />
        <meta name="referrer" content="no-referrer" />
        <meta name="color-scheme" content="light dark" />
        <title>{title}</title>
        {meta}
        <style dangerouslySetInnerHTML={{ __html: styles.css }} />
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

interface MessageGroup {
  /** The thread's number, or null for a run of messages outside any thread. */
  thread: number | null;
  /** The position of its first message in the transcript. */
  start: number;
  messages: TranscriptMessage[];
}

/** Consecutive messages of one thread together, and runs outside a thread together. */
function groupByThread(messages: TranscriptMessage[]): MessageGroup[] {
  const groups: MessageGroup[] = [];
  messages.forEach((message, index) => {
    const thread = message.thread ?? null;
    const last = groups.at(-1);
    if (last && last.thread === thread) last.messages.push(message);
    else groups.push({ thread, start: index, messages: [message] });
  });
  return groups;
}

/** How many tints people cycle through; each has a class in the stylesheet. */
const PERSON_TINTS = 6;

/** Each person's tint, by order of first appearance: the page allows no inline style. */
function tintsByPerson(messages: TranscriptMessage[]): Map<string, number> {
  const tints = new Map<string, number>();
  for (const message of messages) {
    if (!message.from_agent && !tints.has(message.sender_label)) {
      tints.set(message.sender_label, (tints.size % PERSON_TINTS) + 1);
    }
  }
  return tints;
}

/** How many faces a thread's header shows before "+N". */
const MAX_FACES = 4;

/** A thread card's header: its size, who took part and, while folded, its first line. */
function ThreadSummary({ messages, people }: { messages: TranscriptMessage[]; people: Map<string, number> }) {
  const speakers = [...new Map(messages.map((message) => [message.sender_label, message])).values()];
  const first = firstLine(messages);
  return (
    <summary>
      <b>Thread</b>
      <span className="dot" aria-hidden="true">
        ·
      </span>
      <span>{messages.length} messages</span>
      {first && <span className="first">{first}</span>}
      <span className="sr-only">{` with ${listNames(speakers.map((message) => message.sender_label))}`}</span>
      <span className="faces" aria-hidden="true">
        {speakers.slice(0, MAX_FACES).map((message) => (
          <span
            key={message.sender_label}
            className={message.from_agent ? "avatar is-agent" : `avatar p${people.get(message.sender_label) ?? 1}`}
          >
            {initial(message.sender_label)}
          </span>
        ))}
        {speakers.length > MAX_FACES && <span className="more">+{speakers.length - MAX_FACES}</span>}
      </span>
      <span className="caret" aria-hidden="true" />
    </summary>
  );
}

/** "A", "A and B", "A, B and C". */
function listNames(names: string[]): string {
  return names.length < 2 ? (names[0] ?? "") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;
}

const FIRST_LINE_LENGTH = 90;

/** A thread's first line a person wrote with words in it, as plain text, else the
 * Agent's. Many threads open with a bare mention of the Agent and get the same reply, so
 * neither tells them apart. */
function firstLine(messages: TranscriptMessage[]): string | null {
  const lines = messages.flatMap((message) => {
    const text = message.content.replace(/[`*_>#[\]]/g, "").replace(/\s+/g, " ").trim();
    return text.replace(/@\S+/g, "").trim() === "" ? [] : [{ text, fromAgent: message.from_agent }];
  });
  const text = (lines.find((line) => !line.fromAgent) ?? lines[0])?.text;
  if (!text) return null;
  return text.length > FIRST_LINE_LENGTH ? `${text.slice(0, FIRST_LINE_LENGTH).trimEnd()}…` : text;
}

/** An avatar's letter: a numbered user's number, otherwise the label's first letter. */
function initial(label: string): string {
  const numbered = /^User (\d+)$/.exec(label);
  if (numbered) return numbered[1];
  return (Array.from(label.trim())[0] ?? "?").toLocaleUpperCase();
}

/** A run of messages like a chat: people on the right in their tint, the Agent on the left. */
function Messages({ messages, people }: { messages: TranscriptMessage[]; people: Map<string, number> }) {
  return (
    <ol className="messages">
      {messages.map((message, index) => {
        // Who is speaking shows only when the speaker changes.
        const speaks = index === 0 || messages[index - 1].sender_label !== message.sender_label;
        const kind = message.from_agent ? "agent" : `participant p${people.get(message.sender_label) ?? 1}`;
        return (
          <li key={index} className={speaks ? `message ${kind} speaks` : `message ${kind}`}>
            {speaks && (
              <span className="avatar" aria-hidden="true">
                {initial(message.sender_label)}
              </span>
            )}
            {speaks && (
              <span className="sender">
                {message.sender_label}
                {message.from_agent && <span className="tag">Agent</span>}
              </span>
            )}
            <div className="body">
              <TranscriptMarkdown content={message.content} />
            </div>
          </li>
        );
      })}
    </ol>
  );
}
