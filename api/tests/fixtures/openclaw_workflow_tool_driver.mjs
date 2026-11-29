// Drives the OpenClaw agentbarn-workflows plugin through the plugin API it registers with.
//
// Usage: node openclaw_workflow_tool_driver.mjs <plugin-index.js> <steps.json>
// Each step is {"params": {...}, "ctx": {...}}; the tool is built from its factory with the step's
// ctx, as the gateway builds it for each run. A step {"command": "<name>", "ctx": {...}} runs that
// registered command's handler with the ctx, as OpenClaw does for a slash command.
// Prints one JSON line: {"hooks": [...], "commands": [...], "tools": [...], "results": [...]}, one
// result per step.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [, , pluginPath, stepsPath] = process.argv;
const { default: plugin } = await import(pathToFileURL(pluginPath).href);

const hooks = new Map();
const tools = new Map();
const commands = new Map();
plugin.register({
  on(name, handler) {
    hooks.set(name, handler);
  },
  registerTool(tool, options) {
    tools.set(options?.name ?? tool.name, typeof tool === "function" ? tool : () => tool);
  },
  registerCommand(command) {
    commands.set(command.name, command);
  },
});

const results = [];
let call = 0;
for (const step of JSON.parse(readFileSync(stepsPath, "utf8"))) {
  if (step.command) {
    const command = commands.get(step.command);
    results.push(command ? await command.handler(step.ctx ?? {}) : "unregistered");
    continue;
  }
  const tool = tools.get("agentbarn_workflow")(step.ctx ?? {});
  results.push(await tool.execute(`call-${call++}`, step.params));
}
console.log(JSON.stringify({
  hooks: [...hooks.keys()].sort(),
  commands: [...commands.values()].map(({ handler, ...definition }) => definition),
  tools: [...tools.values()].map((build) => build({})).map(({ name, description, parameters }) => ({ name, description, parameters })),
  results,
}));
