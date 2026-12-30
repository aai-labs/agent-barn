// A scripted model on the LLM proxy's port, and the client that asks the gateway for each turn.
// It calls the turn's tool the given number of times, then replies. The last turns are runs of a
// scheduled job that keeps one session, so OpenClaw gives them all the same run ID.
import { execFile } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { promisify } from "node:util";

const { turns, scheduled, token } = JSON.parse(readFileSync("/in/ask.json", "utf8"));
const answers = {};
let turn;

createServer(async (request, response) => {
  let body = "";
  for await (const part of request) body += part;
  if (request.method !== "POST") return response.end('{"data":[]}');
  const { messages } = JSON.parse(body);
  const asked = messages.findLastIndex((message) => message.role === "user");
  const results = messages.slice(asked).filter((message) => message.role === "tool");
  answers[turn.name].results = results.map(({ content }) =>
    typeof content === "string" ? content : content.map((part) => part.text ?? "").join("\n"),
  );
  answers[turn.name].modelCalls += 1;
  const calling = results.length < turn.calls;
  const call = { index: 0, id: `call_${turn.name}_${results.length}`, type: "function" };
  const delta = calling
    ? { tool_calls: [{ ...call, function: { name: turn.tool, arguments: JSON.stringify(turn.args) } }] }
    : { content: "It is saved." };
  const chunk = (part, finish_reason) =>
    `data: ${JSON.stringify({ id: "1", object: "chat.completion.chunk", created: 1, model: "m", choices: [{ index: 0, delta: part, finish_reason }] })}\n\n`;
  response.writeHead(200, { "content-type": "text/event-stream" });
  response.end(
    `${chunk({ role: "assistant", ...delta }, null)}${chunk({}, calling ? "tool_calls" : "stop")}data: [DONE]\n\n`,
  );
}).listen(8090, "127.0.0.1");

async function cron(...args) {
  const { stdout } = await promisify(execFile)("openclaw", ["cron", ...args, "--json", "--token", token]);
  return JSON.parse(stdout);
}

async function ask() {
  for (const deadline = Date.now() + 90_000; Date.now() < deadline; ) {
    try {
      const reply = await fetch("http://127.0.0.1:18789/v1/chat/completions", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          authorization: `Bearer ${token}`,
          "x-openclaw-session-key": `connection:c1:${turn.name}`,
        },
        body: JSON.stringify({ model: "openclaw", messages: [{ role: "user", content: "Save the list." }] }),
      });
      if (reply.status !== 503) return (await reply.json()).choices?.[0].message.content ?? `HTTP ${reply.status}`;
    } catch {
      // Not listening yet.
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  process.exit(1);
}

const start = (next) => {
  turn = next;
  answers[turn.name] = { modelCalls: 0, results: [] };
};
for (const next of turns) {
  start(next);
  answers[turn.name].reply = await ask();
}
const every = ["--every", "24h", "--session", "session:daily", "--message", "Save the list.", "--no-deliver"];
const job = await cron("add", "--name", "daily", ...every);
for (let run = 1; run <= scheduled.runs; run += 1) {
  start({ ...scheduled, name: `scheduled-${run}` });
  await cron("run", job.id, "--wait", "--poll-interval", "200ms");
}
writeFileSync("/out/turns.json", JSON.stringify(answers));
process.exit(0);
