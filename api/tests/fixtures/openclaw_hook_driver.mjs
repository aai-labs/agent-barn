// Drives an OpenClaw plugin's hooks and prints what each one returned, so tests
// can assert on decisions a plugin makes rather than on its source text.
//
// Usage: node openclaw_hook_driver.mjs <plugin-index.js> <steps.json>
// where steps.json is [{ "hook": ..., "event": {...}, "ctx": {...} }, ...]. A step with
// "global" instead of "hook" calls the function the plugin put on globalThis under
// Symbol.for(global), with the step's event. A step with "call" returns the tool's params
// after the hook. A step with "advanceMs" moves Date.now on. A step with "together" runs
// its list of hook steps at once and gives the list of their results.
// An optional third file gives { "pluginConfig": {...}, "slack": {...} }. "slack"
// maps a Slack API method to its reply, or to { "throw": message }. "ingest" is the
// HTTP status every other request gets, or { "throw": message }, or a list of JSON
// bodies, or { "throw": message }, that the other requests get in turn. "room" is the
// same kind of list for listen-in room checks alone; there a reply may also be
// { "status": code }, { "text": body } or { "hang": true }, which answers only when the
// caller gives up. Releasing a post always answers 204. Requests are
// printed with the results, as { "results": [...], "requests": [...] }. With
// "loggerThrows", the plugin's logger throws on info and not on warn.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [, , pluginPath, stepsPath, setupPath] = process.argv;
const setup = setupPath ? JSON.parse(readFileSync(setupPath, "utf8")) : {};
const requests = [];
const ingestReplies = Array.isArray(setup.ingest) ? [...setup.ingest] : undefined;
const roomReplies = [...(setup.room ?? [])];

function untilAborted(signal) {
  return new Promise((_resolve, reject) => {
    // AbortSignal.timeout doesn't keep Node running by itself.
    const alive = setTimeout(() => {
      console.error("the caller set no time limit under 5 seconds");
      process.exit(3);
    }, 5000);
    signal?.addEventListener("abort", () => {
      clearTimeout(alive);
      reject(signal.reason);
    });
  });
}

async function answerRoomRequest(url, options) {
  const method = options?.method;
  const body = JSON.parse(options?.body ?? "null");
  requests.push({ url, method, authorization: options?.headers?.Authorization, body });
  if (method === "DELETE") return { ok: true, status: 204 };
  const reply = roomReplies.shift() ?? { throw: "no reply left" };
  if (reply.throw) throw new Error(reply.throw);
  if (reply.hang) await untilAborted(options?.signal);
  const status = reply.status ?? 200;
  return { ok: status < 400, status, json: async () => ("text" in reply ? JSON.parse(reply.text) : reply) };
}

if (setup.slack || setup.ingest || setup.room) {
  globalThis.fetch = async (url, options) => {
    const parsed = new URL(url);
    if (setup.room && parsed.pathname.includes("/listen-in/posts")) return answerRoomRequest(url, options);
    if (parsed.hostname !== "slack.com") {
      requests.push({ url, authorization: options?.headers?.Authorization, body: JSON.parse(options?.body ?? "null") });
      if (ingestReplies) {
        const reply = ingestReplies.shift() ?? {};
        if (reply.throw) throw new Error(reply.throw);
        return { ok: true, status: 200, json: async () => reply };
      }
      if (setup.ingest?.throw) throw new Error(setup.ingest.throw);
      const status = setup.ingest ?? 200;
      return { ok: status < 400, status, json: async () => ({}) };
    }
    const method = parsed.pathname.split("/").pop();
    requests.push({
      method,
      params: Object.fromEntries(parsed.searchParams),
      authorization: options?.headers?.Authorization,
    });
    const reply = setup.slack[method] ?? { ok: false, error: "unknown_method" };
    if (reply.throw) throw new Error(reply.throw);
    return { json: async () => reply };
  };
}

const { default: plugin } = await import(pathToFileURL(pluginPath).href);

const handlers = new Map();
plugin.register({
  pluginConfig: setup.pluginConfig,
  logger: setup.loggerThrows
    ? {
        info() {
          throw new Error("logger down");
        },
        warn() {},
      }
    : undefined,
  on(name, fn) {
    handlers.set(name, fn);
  },
});

const realNow = Date.now;
let clockOffset = 0;
Date.now = () => realNow() + clockOffset;

async function runHook(step) {
  const handler = handlers.get(step.hook);
  if (!handler) {
    console.error(`no handler registered for hook: ${step.hook}`);
    process.exit(2);
  }
  const result = await handler(step.event ?? {}, step.ctx ?? {});
  // "call" gives the params the tool would run with: OpenClaw merges a hook's over the call's.
  return step.call ? { ...step.event.params, ...result?.params } : (result ?? null);
}

const results = [];
for (const step of JSON.parse(readFileSync(stepsPath, "utf8"))) {
  if (step.advanceMs) {
    clockOffset += step.advanceMs;
    results.push(null);
    continue;
  }
  if (step.global) {
    results.push((await globalThis[Symbol.for(step.global)](step.event ?? {})) ?? null);
    continue;
  }
  results.push(step.together ? await Promise.all(step.together.map(runHook)) : await runHook(step));
}
// Let work a hook started without awaiting, such as a report, finish first.
await new Promise((resolve) => setTimeout(resolve, 20));
console.log(JSON.stringify(setupPath ? { results, requests } : results));
