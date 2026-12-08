// Forward each tool a run starts to its agent's communications adapter, which
// shows it live on platforms that support it (Web Chat). The Parent Agent's
// adapter listens on AGENTBARN_LIVE_PORT and each Bot's on its own port.
import http from "node:http";

const LIVE_PORT = Number(process.env.AGENTBARN_LIVE_PORT || 8083);
const POST_TIMEOUT_MS = 2000;
const MAX_RUNS = 200;

const runs = new Map();
const queue = [];
let sending = false;
let agentPorts = new Map();

function portFor(sessionKey) {
  const agent = /^agent:([^:]+):/i.exec(sessionKey)?.[1]?.toLowerCase();
  return (agent && agentPorts.get(agent)) || LIVE_PORT;
}

function remember(runId, sessionKey) {
  runs.delete(runId);
  runs.set(runId, sessionKey);
  if (runs.size > MAX_RUNS) runs.delete(runs.keys().next().value);
}

function enqueue(body) {
  queue.push(body);
  if (!sending) sendNext();
}

function sendNext() {
  const body = queue.shift();
  if (!body) {
    sending = false;
    return;
  }
  sending = true;
  const data = JSON.stringify(body.event);
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    sendNext();
  };
  const req = http.request({
    host: "127.0.0.1",
    port: body.port,
    method: "POST",
    path: "/live",
    headers: { "content-type": "application/json", "content-length": Buffer.byteLength(data) },
    timeout: POST_TIMEOUT_MS,
  });
  req.on("response", (res) => {
    res.resume();
    res.on("end", finish);
    res.on("error", finish);
  });
  req.on("timeout", () => req.destroy());
  req.on("error", finish);
  req.on("close", finish);
  req.end(data);
}

function handle(evt) {
  if (!evt || !evt.runId) return;
  const data = evt.data || {};
  if (evt.stream === "lifecycle") {
    if (data.phase === "start" && evt.sessionKey) remember(evt.runId, evt.sessionKey);
    if (data.phase === "end" || data.phase === "error") runs.delete(evt.runId);
    return;
  }
  if (!runs.has(evt.runId) && evt.sessionKey) remember(evt.runId, evt.sessionKey);
  const sessionKey = runs.get(evt.runId);
  if (!sessionKey) return;

  if (evt.stream !== "item" || data.kind !== "tool" || data.phase !== "start") return;
  if (data.hideFromChannelProgress || !data.name) return;
  enqueue({
    port: portFor(sessionKey),
    event: { session_key: sessionKey, tool: String(data.name), detail: String(data.meta || "") },
  });
}

export default {
  id: "agentbarn-live",
  name: "Agent Barn live updates",
  description: "Forward each tool a run starts to the communications adapter",
  register(api) {
    agentPorts = new Map(
      Object.entries(api.pluginConfig?.agentPorts ?? {})
        .filter(([, port]) => Number.isInteger(port))
        .map(([agent, port]) => [agent.toLowerCase(), port]),
    );
    api.runtime.events.onAgentEvent(handle);
  },
};
