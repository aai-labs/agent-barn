// Drives the OpenClaw agentbarn-live plugin with OpenClaw agent events so tests
// can assert on what it really posts to the adapter.
//
// Usage: node openclaw_live_driver.mjs <plugin-index.js> <events.json>
// where events.json is a list of agent events ({ runId, stream, data, sessionKey? }).
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [, , pluginPath, eventsPath] = process.argv;

const { default: plugin } = await import(pathToFileURL(pluginPath).href);

let listener;
plugin.register({
  runtime: {
    events: {
      onAgentEvent(fn) {
        listener = fn;
        return () => {};
      },
    },
  },
});

for (const event of JSON.parse(readFileSync(eventsPath, "utf8"))) {
  listener(event);
}
