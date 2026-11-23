// Let the Agent manage workflows for the person it is chatting with.
//
// Registers an `agentbarn_workflow` tool that runs the in-pod `agentbarn-workflow` command, so the
// command stays the one client of the workflow routes. The command needs the conversation the turn
// belongs to: it asks Agent Barn for a chat grant for that conversation, which is issued only for a
// Member who wrote there moments ago. OpenClaw builds the tool for each run with the run's session
// key, which carries the Communications conversation, and the plugin hands it to the command.
import { spawn } from "node:child_process";
import fs from "node:fs";
import { join as joinPath } from "node:path";

const TOOL = "agentbarn_workflow";
const MAIN_AGENT = "main";
const SECRET_ROOT = process.env.BOT_SECRET_ROOT || "/run/agentbarn/bots";
const AGENT_NAME = /^[A-Za-z0-9-]+$/;
const IDENTITY_NAMES = ["AGENT_ID", "INGEST_URL", "INGEST_API_KEY", "ARTIFACT_URL", "ARTIFACT_API_KEY", "ARTIFACT_MAX_BYTES"];
const ACTIONS = ["list", "show", "create", "start", "runs", "run"];
const RUN_STATUSES = ["active", "settled"];
// A Communications conversation's session key names its Connection; others cannot carry a Member's authority.
const CONVERSATION = "connection:";
const COMMAND_TIMEOUT_MS = 150_000;
const NO_CONVERSATION =
  "Workflows can only be managed for a person who asked in Agent Barn Web Chat. " +
  "Ask them to make the request there, or to use the Workflows page in the dashboard.";
const UNAVAILABLE = "Agent Barn workflows are unavailable right now, so nothing was confirmed.";

const PARAMETERS = {
  type: "object",
  properties: {
    action: { type: "string", enum: ACTIONS },
    workflow_id: { type: "string", description: "The workflow's id, for show and start (or a runs filter)." },
    version_id: {
      type: "string",
      description: "For start: the version you showed the person (its `version.id`). Defaults to the latest.",
    },
    title: { type: "string", description: "For start: a short title for this run." },
    request_id: {
      type: "string",
      description: "For start: a UUID to reuse when retrying the same start, so the run starts once.",
    },
    inputs: { type: "object", description: "For start: each input key from show, with the value the person gave." },
    workflow: {
      type: "object",
      description:
        "For create: {name, description?, steps: [{goal, type?: 'agent'|'approval', allowed_decisions?: " +
        "['approve','request_changes','reject']}], inputs?: [{description, type?: 'text'|'number'|'boolean'|'file', " +
        "required?}]}. An Approval step's goal is what the person deciding should check, and it must follow an Agent step.",
    },
    run_id: { type: "string", description: "The run's id, for run." },
    archived: { type: "boolean", description: "For list: archived workflows instead." },
    waiting: { type: "boolean", description: "For runs: only runs waiting for a person's decision." },
    status: { type: "string", enum: RUN_STATUSES, description: "For runs: a filter." },
    page: { type: "integer", minimum: 1, description: "For list and runs." },
  },
  required: ["action"],
};

const identities = new Map();

const command = () => process.env.AGENTBARN_WORKFLOW_COMMAND || "/usr/local/bin/agentbarn-workflow";

function agentOf(ctx) {
  if (ctx?.agentId) return ctx.agentId;
  const scoped = /^agent:([^:]+):/.exec(ctx?.sessionKey ?? "");
  return scoped ? scoped[1] : MAIN_AGENT;
}

const workspace = (agent) =>
  `${process.env.HOME}/.openclaw/${agent === MAIN_AGENT ? "workspace" : `workspace-${agent}`}`;

// The pod's identity for the main agent; a Bot's from its own Secret, so it acts as that Bot.
function identity(agent) {
  if (agent === MAIN_AGENT) return {};
  if (identities.has(agent)) return identities.get(agent);
  if (!AGENT_NAME.test(agent)) return null;
  const values = {};
  for (const name of IDENTITY_NAMES) {
    try {
      values[name] = fs.readFileSync(joinPath(SECRET_ROOT, agent, name), "utf8");
    } catch {
      values[name] = "";
    }
  }
  if (values.AGENT_ID !== agent || !values.INGEST_URL || !values.INGEST_API_KEY) return null;
  identities.set(agent, values);
  return values;
}

function run(agent, argv, stdin, sessionKey) {
  return new Promise((resolve) => {
    const own = identity(agent);
    if (own === null) {
      resolve({ ok: false, output: UNAVAILABLE });
      return;
    }
    let stdout = "";
    let stderr = "";
    let child;
    try {
      child = spawn(command(), argv, {
        cwd: workspace(agent),
        env: { ...process.env, ...own, AGENTBARN_SESSION_KEY: sessionKey },
      });
    } catch {
      resolve({ ok: false, output: UNAVAILABLE });
      return;
    }
    // Our own timer rather than spawn's, which is left running when the command never starts.
    const timer = setTimeout(() => child.kill(), COMMAND_TIMEOUT_MS);
    const settle = (result) => {
      clearTimeout(timer);
      resolve(result);
    };
    child.stdout.on("data", (chunk) => (stdout += chunk));
    child.stderr.on("data", (chunk) => (stderr += chunk));
    child.on("error", () => settle({ ok: false, output: UNAVAILABLE }));
    child.on("close", (code) =>
      settle(
        code === 0
          ? { ok: true, output: stdout.trim() }
          : { ok: false, output: stderr.trim() || "The workflow command failed, so nothing was confirmed." },
      ),
    );
    child.stdin.on("error", () => {});
    child.stdin.end(stdin);
  });
}

const isObject = (value) => Boolean(value) && typeof value === "object" && !Array.isArray(value);
const pageOption = (page) => (Number.isInteger(page) && page >= 1 ? [`--page=${page}`] : []);

// The command line and standard input for one tool call, or what is missing from it. Option values
// are joined to their option (`--title=-v`) so a value starting with a dash is not read as another option.
function argvFor(params) {
  const { action } = params;
  if (action === "list") return [["list", ...(params.archived === true ? ["--archived"] : []), ...pageOption(params.page)], ""];
  if (action === "show") {
    if (!params.workflow_id) return "show needs a workflow_id.";
    return [["show", String(params.workflow_id)], ""];
  }
  if (action === "create") {
    if (!isObject(params.workflow)) return "create needs the workflow: a name and its steps.";
    return [["create"], JSON.stringify(params.workflow)];
  }
  if (action === "start") {
    if (!params.workflow_id) return "start needs a workflow_id.";
    const inputs = params.inputs ?? {};
    if (!isObject(inputs)) return "inputs must be an object of input key to value.";
    const options = [];
    for (const name of ["version_id", "title", "request_id"]) {
      if (params[name]) options.push(`--${name.replace("_", "-")}=${params[name]}`);
    }
    return [["start", String(params.workflow_id), ...options], JSON.stringify(inputs)];
  }
  if (action === "runs") {
    return [
      [
        "runs",
        ...(params.workflow_id ? [`--workflow-id=${params.workflow_id}`] : []),
        ...(params.waiting === true ? ["--waiting"] : []),
        ...(RUN_STATUSES.includes(params.status) ? [`--status=${params.status}`] : []),
        ...pageOption(params.page),
      ],
      "",
    ];
  }
  if (action === "run") {
    if (!params.run_id) return "run needs a run_id.";
    return [["run", String(params.run_id)], ""];
  }
  return `action must be one of: ${ACTIONS.join(", ")}.`;
}

const textResult = (value) => ({ content: [{ type: "text", text: JSON.stringify(value) }], details: value });

async function executeTool(ctx, params) {
  const built = argvFor(isObject(params) ? params : {});
  if (typeof built === "string") return textResult({ error: built });
  const sessionKey = typeof ctx?.sessionKey === "string" ? ctx.sessionKey : "";
  if (!sessionKey.includes(CONVERSATION)) return textResult({ error: NO_CONVERSATION });
  const [argv, stdin] = built;
  const { ok, output } = await run(agentOf(ctx), argv, stdin, sessionKey);
  if (!ok) return textResult({ error: output });
  try {
    return textResult(JSON.parse(output));
  } catch {
    return textResult({ result: output });
  }
}

export default {
  id: "agentbarn-workflows",
  name: "Agent Barn Workflows",
  description: "Give the Agent a workflow tool that acts for the person it is chatting with",
  register(api) {
    const { AGENT_ID, INGEST_URL, INGEST_API_KEY } = process.env;
    if (!AGENT_ID || !INGEST_URL || !INGEST_API_KEY) return;

    api.registerTool((ctx) => ({
      name: TOOL,
      label: "Agent Barn Workflow",
      description:
        "Manage Agent Barn workflows for the person you are chatting with, with their authority: `list` and " +
        "`show` workflows, `create` one they confirmed, `start` a run as you with the inputs they gave, and follow " +
        "runs with `runs` and `run`. You cannot approve, reject, request changes, cancel or re-run: give the " +
        "person the run's `run_page_url` to decide there.",
      parameters: PARAMETERS,
      execute: (_toolCallId, params) => executeTool(ctx, params),
    }), { name: TOOL });
  },
};
