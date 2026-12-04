// Every scheduled agent turn keeps Agent Barn's compulsory tools on top of its own toolsAllow.
// OpenClaw's cron tool lets the model cap a job to a few tools; jobs narrowed that way would
// lose the Task tool, the shell our commands run through, Skills and memory. The cap is kept
// and joined with agentbarn-cron-compulsory-tools.js at the one entry every cron agent turn
// takes, runCronIsolatedAgentTurn. Fails the build when that entry is not found exactly once.
import fs from "node:fs";
import path from "node:path";

const dist = process.argv[2];
const helper = process.argv[3];
const ENTRY = "async function runCronIsolatedAgentTurn(params) {\n";
const IMPORT = 'import { withAgentBarnCompulsoryTools } from "./agentbarn-cron-compulsory-tools.js";\n';
const CALL = "\tparams = withAgentBarnCompulsoryTools(params);\n";

const matches = fs
  .readdirSync(dist)
  .filter((name) => name.endsWith(".js"))
  .filter((name) => fs.readFileSync(path.join(dist, name), "utf8").includes(ENTRY));
if (matches.length !== 1) {
  throw new Error(`Expected runCronIsolatedAgentTurn in one file, found ${matches.length}; review the cron tools patch.`);
}
const target = path.join(dist, matches[0]);
let source = fs.readFileSync(target, "utf8");
if (!source.includes(CALL)) {
  if (source.split(ENTRY).length !== 2) throw new Error("runCronIsolatedAgentTurn is defined more than once.");
  source = IMPORT + source.replace(ENTRY, ENTRY + CALL);
  fs.writeFileSync(target, source);
}
fs.copyFileSync(helper, path.join(dist, "agentbarn-cron-compulsory-tools.js"));
