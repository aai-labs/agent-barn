// Drives the OpenClaw agentbarn-workflows plugin through the plugin API it registers with.
//
// Usage: node openclaw_workflow_tool_driver.mjs <plugin-index.js> <steps.json>
// Each step is {"params": {...}, "ctx": {...}}; the tool is built from its factory with the step's
// ctx, as the gateway builds it for each run. A step {"hook": "reply_dispatch", "event": {...}} runs
// that hook with a dispatcher that records what it sends; its result is
// {"returned": ..., "sent": [...], "processed": [...], "idle": [...]}.
// Prints one JSON line: {"hooks": [...], "tools": [...], "results": [...]}, one result per step.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [, , pluginPath, stepsPath] = process.argv;
const { default: plugin } = await import(pathToFileURL(pluginPath).href);

const hooks = new Map();
const tools = new Map();
plugin.register({
  on(name, handler) {
    hooks.set(name, handler);
  },
  registerTool(tool, options) {
    tools.set(options?.name ?? tool.name, typeof tool === "function" ? tool : () => tool);
  },
});

const results = [];
let call = 0;
async function runHook(step) {
  const handler = hooks.get(step.hook);
  if (!handler) return { returned: "unregistered", sent: [], processed: [], idle: [] };
  const sent = [];
  const processed = [];
  const idle = [];
  const dispatcher = {
    sendToolResult: () => true,
    sendBlockReply: () => true,
    sendFinalReply: (payload) => sent.push(payload) > 0,
    getQueuedCounts: () => ({ tool: 0, block: 0, final: sent.length }),
    getFailedCounts: () => ({ tool: 0, block: 0, final: 0 }),
    waitForIdle: async () => {},
    markComplete: () => {},
  };
  const ctx = {
    cfg: {},
    dispatcher,
    recordProcessed: (outcome, options) => processed.push([outcome, options ?? null]),
    markIdle: (reason) => idle.push(reason),
    ...step.ctx,
  };
  const returned = await handler(step.event ?? {}, ctx);
  return { returned: returned ?? null, sent, processed, idle };
}

for (const step of JSON.parse(readFileSync(stepsPath, "utf8"))) {
  if (step.hook) {
    results.push(await runHook(step));
    continue;
  }
  const tool = tools.get("agentbarn_workflow")(step.ctx ?? {});
  results.push(await tool.execute(`call-${call++}`, step.params));
}
console.log(JSON.stringify({
  hooks: [...hooks.keys()].sort(),
  tools: [...tools.values()].map((build) => build({})).map(({ name, description, parameters }) => ({ name, description, parameters })),
  results,
}));
