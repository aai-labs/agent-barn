// Drives an OpenClaw plugin's hooks and prints what each one returned, so tests
// can assert on decisions a plugin makes rather than on its source text.
//
// Usage: node openclaw_hook_driver.mjs <plugin-index.js> <steps.json>
// where steps.json is [{ "hook": ..., "event": {...}, "ctx": {...} }, ...]. A step with
// "global" instead of "hook" calls the function the plugin put on globalThis under
// Symbol.for(global), with the step's event. A step with "call" returns the tool's params
// after the hook. A step with "advanceMs" moves Date.now on.
// An optional third file gives { "pluginConfig": {...}, "slack": {...} }. "slack"
// maps a Slack API method to its reply, or to { "throw": message }. "ingest" is the
// HTTP status every other request gets, or { "throw": message }, or a list of JSON
// bodies, or { "throw": message }, that the other requests get in turn. Requests are
// printed with the results, as { "results": [...], "requests": [...] }. With
// "loggerThrows", the plugin's logger throws on info and not on warn.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [, , pluginPath, stepsPath, setupPath] = process.argv;
const setup = setupPath ? JSON.parse(readFileSync(setupPath, "utf8")) : {};
const requests = [];
const ingestReplies = Array.isArray(setup.ingest) ? [...setup.ingest] : undefined;
if (setup.slack || setup.ingest) {
  globalThis.fetch = async (url, options) => {
    const parsed = new URL(url);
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
  const handler = handlers.get(step.hook);
  if (!handler) {
    console.error(`no handler registered for hook: ${step.hook}`);
    process.exit(2);
  }
  const result = await handler(step.event ?? {}, step.ctx ?? {});
  // "call" gives the params the tool would run with: OpenClaw merges a hook's over the call's.
  results.push(step.call ? { ...step.event.params, ...result?.params } : (result ?? null));
}
// Let work a hook started without awaiting, such as a report, finish first.
await new Promise((resolve) => setTimeout(resolve, 20));
console.log(JSON.stringify(setupPath ? { results, requests } : results));
