// Drives the OpenClaw agentbarn-workflows plugin through the plugin API it registers with.
//
// Usage: node openclaw_workflow_tool_driver.mjs <plugin-index.js> <steps.json>
// Each step is {"params": {...}, "ctx": {...}}; the tool is built from its factory with the step's
// ctx, as the gateway builds it for each run.
// Prints one JSON line: {"hooks": [...], "tools": [...], "results": [...]}, one result per step.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [, , pluginPath, stepsPath] = process.argv;
const { default: plugin } = await import(pathToFileURL(pluginPath).href);

const hooks = [];
const tools = new Map();
plugin.register({
  on(name) {
    hooks.push(name);
  },
  registerTool(tool, options) {
    tools.set(options?.name ?? tool.name, typeof tool === "function" ? tool : () => tool);
  },
});

const results = [];
let call = 0;
for (const step of JSON.parse(readFileSync(stepsPath, "utf8"))) {
  const tool = tools.get("agentbarn_workflow")(step.ctx ?? {});
  results.push(await tool.execute(`call-${call++}`, step.params));
}
console.log(JSON.stringify({
  hooks: hooks.sort(),
  tools: [...tools.values()].map((build) => build({})).map(({ name, description, parameters }) => ({ name, description, parameters })),
  results,
}));
