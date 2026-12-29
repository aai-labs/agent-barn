// A fake model on the LLM proxy's port, and the client that asks the gateway about an image.
import { readFileSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";

const { png, token } = JSON.parse(readFileSync("/in/ask.json", "utf8"));

createServer(async (request, response) => {
  let body = "";
  for await (const part of request) body += part;
  if (request.method !== "POST") return response.end('{"data":[]}');
  writeFileSync("/out/request.json", body);
  const chunk = (delta, finish_reason) =>
    `data: ${JSON.stringify({ id: "1", object: "chat.completion.chunk", created: 1, model: "m", choices: [{ index: 0, delta, finish_reason }] })}\n\n`;
  response.writeHead(200, { "content-type": "text/event-stream" });
  response.end(`${chunk({ role: "assistant", content: "seen" }, null)}${chunk({}, "stop")}data: [DONE]\n\n`);
}).listen(8090, "127.0.0.1");

const content = [
  { type: "text", text: "What is this?" },
  { type: "image_url", image_url: { url: `data:image/png;base64,${png}` } },
];
for (const deadline = Date.now() + 90_000; Date.now() < deadline; ) {
  try {
    const reply = await fetch("http://127.0.0.1:18789/v1/chat/completions", {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${token}` },
      body: JSON.stringify({ model: "openclaw", messages: [{ role: "user", content }] }),
    });
    writeFileSync("/out/reply.json", JSON.stringify({ status: reply.status, body: await reply.text() }));
    if (reply.status !== 503) process.exit(0);
  } catch {
    // Not listening yet.
  }
  await new Promise((resolve) => setTimeout(resolve, 500));
}
process.exit(1);
