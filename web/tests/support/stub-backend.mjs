import { createServer } from "node:http";

import { PUBLIC_TRANSCRIPTS, SHARE_TOKENS } from "./shared-transcript-fixtures.mjs";

const PORT = Number(process.env.STUB_BACKEND_PORT ?? 3013);
const PUBLIC_TRANSCRIPT_PATH = "/api/v1/public/shared-transcripts/";
const WEB_CHAT_THREAD_DETAILS_PATH =
  /^\/api\/v1\/organizations\/[^/]+\/agents\/[^/]+\/web-chat\/threads\/([^/]+)\/details$/;

createServer((request, response) => {
  request.resume();
  const url = new URL(request.url ?? "/", "http://stub");

  // Share Link pages read their transcript from the web app's server, which page.route()
  // can't intercept, so the stub answers those reads from fixed fixtures.
  if (request.method === "GET" && url.pathname.startsWith(PUBLIC_TRANSCRIPT_PATH)) {
    const token = decodeURIComponent(url.pathname.slice(PUBLIC_TRANSCRIPT_PATH.length));
    if (token === SHARE_TOKENS.busy) {
      response.writeHead(429, { "Content-Type": "application/json", "Retry-After": "7" });
      response.end(JSON.stringify({ detail: "Too many requests" }));
      return;
    }
    if (token === SHARE_TOKENS.failing) {
      response.writeHead(500, { "Content-Type": "text/plain" });
      response.end("Internal Server Error");
      return;
    }
    if (token === SHARE_TOKENS.garbled) {
      response.writeHead(200, { "Content-Type": "text/html" });
      response.end("<html>a proxy's error page</html>");
      return;
    }
    if (token === SHARE_TOKENS.unreachable) {
      // Drops the connection, as a backend that is down would: the web app's fetch throws.
      request.socket.destroy();
      return;
    }
    const transcript = PUBLIC_TRANSCRIPTS[token];
    response.writeHead(transcript ? 200 : 404, { "Content-Type": "application/json" });
    response.end(JSON.stringify(transcript ?? { detail: "Shared Transcript not found" }));
    return;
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
