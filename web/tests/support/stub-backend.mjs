import { randomBytes } from "node:crypto";
import { createServer } from "node:http";

import { PUBLIC_TRANSCRIPTS, SHARE_TOKENS } from "./shared-transcript-fixtures.mjs";

const PORT = Number(process.env.STUB_BACKEND_PORT ?? 3013);
const SHARE_PAGE_PATH = /^\/api\/v1\/public\/shared-transcripts\/([^/]+)\/page$/;
const TOKEN_SHAPE = /^[A-Za-z0-9_-]{43}$/;
const UNAVAILABLE_TITLES = { "not-found": "Not found", busy: "Busy" };

const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (character) => `&#${character.charCodeAt(0)};`);

/** The page the API answers a Share Link with: its status, its card, and what it read. */
function sendSharePage(response, status, data, headers = {}, host = "localhost") {
  const nonce = randomBytes(12).toString("base64url");
  const transcript = data.kind === "found" ? data.transcript : null;
  const title = transcript ? transcript.title : UNAVAILABLE_TITLES[data.kind];
  const card =
    transcript && typeof transcript.title === "string"
      ? `<meta property="og:title" content="${escapeHtml(transcript.title)}">` +
        `<meta property="og:description" content="${escapeHtml(`A conversation with ${transcript.agent_name}, shared from Agent Barn.`)}">` +
        `<meta property="og:image" content="http://${escapeHtml(host)}/share-card.png">`
      : "";
  const json = JSON.stringify(data).replace(/[<>&]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`);
  response.writeHead(status, {
    "Content-Type": "text/html; charset=utf-8",
    "Content-Security-Policy":
      `default-src 'none'; script-src 'self'; style-src 'self' 'nonce-${nonce}'; img-src 'self' data:; ` +
      "font-src 'self'; connect-src 'none'; manifest-src 'self'; base-uri 'none'; form-action 'none'; " +
      "frame-ancestors 'none'; object-src 'none'",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "private, no-store",
    ...headers,
  });
  response.end(
    '<!doctype html><html lang="en"><head><meta charset="utf-8">' +
      `<title>${escapeHtml(title)} · Agent Barn</title>` +
      '<meta name="robots" content="noindex, nofollow, nocache">' +
      `${card}</head><body><div id="root"></div>` +
      `<script type="application/json" id="share-data" nonce="${nonce}">${json}</script>` +
      '<script type="module" src="/share/entry.js"></script></body></html>',
  );
}
const WEB_CHAT_THREAD_DETAILS_PATH =
  /^\/api\/v1\/organizations\/[^/]+\/agents\/[^/]+\/web-chat\/threads\/([^/]+)\/details$/;

createServer((request, response) => {
  request.resume();
  const url = new URL(request.url ?? "/", "http://stub");

  // The API sends the Share Link page itself (api/domains/shared_transcripts/page.py), and
  // the web server forwards /s/{token} to it, so the stub answers with the same page.
  const sharePageToken = SHARE_PAGE_PATH.exec(url.pathname)?.[1];
  if (request.method === "GET" && sharePageToken) {
    const token = decodeURIComponent(sharePageToken);
    if (token === SHARE_TOKENS.failing) {
      response.writeHead(500, { "Content-Type": "text/plain" });
      response.end("Internal Server Error");
      return;
    }
    if (token === SHARE_TOKENS.unreachable) {
      // Drops the connection, as a backend that is down would.
      request.socket.destroy();
      return;
    }
    if (token === SHARE_TOKENS.busy) return sendSharePage(response, 429, { kind: "busy" }, { "Retry-After": "7" });
    // A transcript the page's script can't read.
    if (token === SHARE_TOKENS.garbled) {
      return sendSharePage(response, 200, { kind: "found", transcript: { title: 7 } });
    }
    const transcript = TOKEN_SHAPE.test(token) ? PUBLIC_TRANSCRIPTS[token] : undefined;
    if (!transcript) return sendSharePage(response, 404, { kind: "not-found" });
    return sendSharePage(
      response,
      200,
      { kind: "found", transcript },
      {},
      request.headers["x-forwarded-host"] ?? request.headers.host,
    );
  }

  const webChatThread = WEB_CHAT_THREAD_DETAILS_PATH.exec(url.pathname);
  if (request.method === "GET" && webChatThread) {
    const threadId = decodeURIComponent(webChatThread[1]);
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(
      JSON.stringify({
        thread_id: threadId,
        title: threadId === "main" ? "Main chat" : "New chat",
        last_message_id: null,
        last_occurred_at: null,
        last_content: null,
        archived: false,
      }),
    );
    return;
  }

  response.writeHead(500, { "Content-Type": "text/plain" });
  response.end("Internal Server Error");
}).listen(PORT, "127.0.0.1");
