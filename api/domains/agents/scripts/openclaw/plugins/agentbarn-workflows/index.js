// Let the Agent manage workflows for the person it is chatting with.
//
// Registers an `agentbarn_workflow` tool that runs the in-pod `agentbarn-workflow` command, so the
// command stays the one client of the workflow routes. The command needs the conversation the turn
// belongs to: it asks Agent Barn for a chat grant for that conversation, which is issued only for a
// Member who wrote there moments ago. OpenClaw builds the tool for each run: a Web Chat run's session
// key carries the Communications conversation, and a Slack run carries the Slack channel, thread and
// the person it answers, which Agent Barn checks with Slack itself.
//
// In Slack its `link` action has Agent Barn send the person the run answers a link to link their Slack
// account. With native Slack it also adds `/agentbarn link`, which does the same for the Slack user who typed
// it, in apps whose manifest still declares the command; the reply goes to that person only.
import { spawn } from "node:child_process";
import fs from "node:fs";
import { join as joinPath } from "node:path";

const TOOL = "agentbarn_workflow";
const MAIN_AGENT = "main";
const SECRET_ROOT = process.env.BOT_SECRET_ROOT || "/run/agentbarn/bots";
const AGENT_NAME = /^[A-Za-z0-9-]+$/;
const IDENTITY_NAMES = ["AGENT_ID", "INGEST_URL", "INGEST_API_KEY", "ARTIFACT_URL", "ARTIFACT_API_KEY", "ARTIFACT_MAX_BYTES"];
const ACTIONS = ["list", "show", "create", "start", "proposal", "confirm", "runs", "run", "decide", "link"];
const RUN_STATUSES = ["active", "settled"];
// A Communications conversation's session key names its Connection; others cannot carry a Member's authority.
const CONVERSATION = "connection:";
const SLACK = "slack";
// Inherited conversation names never reach the command; each call names its own.
const CONVERSATION_ENV = /^AGENTBARN_(SESSION_KEY$|SLACK_)/;
const COMMAND_TIMEOUT_MS = 150_000;
const NO_CONVERSATION =
  "Workflows can only be managed for a person who asked in Agent Barn Web Chat or in Slack. " +
  "Ask them to make the request there, or to use the Workflows page in the dashboard.";
const UNAVAILABLE = "Agent Barn workflows are unavailable right now, so nothing was confirmed.";
const NO_ANSWER = "Agent Barn workflows did not answer in time, so whether this happened is unknown. Check before trying again.";
const COMMAND_NAME = "agentbarn";
const SLACK_USER = /^[UW][A-Z0-9]{1,63}$/;
const LINK_TIMEOUT_MS = 60_000;
const LINK_FAILED = "Agent Barn could not link your Slack account just now. Try again shortly.";
const COMMAND_HELP =
  "Type `/agentbarn link` to link your Slack account to Agent Barn, so its Agents here can act for you.";
const SLACK_ONLY = "`/agentbarn` works in Slack.";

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
      description: "For create and start: only when trying again one whose answer was lost, the request id that answer gave. Leave it out otherwise.",
    },
    inputs: { type: "object", description: "For start: each input key from show, with the value the person gave." },
    workflow: {
      type: "object",
      description:
        "For create: {name, description?, steps: [{goal, type?: 'agent'|'approval', allowed_decisions?: " +
        "['approve','request_changes','reject']}], inputs?: [{description, type?: 'text'|'number'|'boolean'|'file', " +
        "required?}]}. An Approval step's goal is what the person deciding should check, and it must follow an Agent step.",
    },
    proposal_id: { type: "string", description: "The proposal's id, for proposal and confirm." },
    run_id: { type: "string", description: "The run's id, for run and decide." },
    decision: {
      type: "string",
      enum: ["approve", "changes", "reject"],
      description: "For decide: what the person's own reply says.",
    },
    archived: { type: "boolean", description: "For list: archived workflows instead." },
    waiting: { type: "boolean", description: "For runs: only runs waiting for a person's decision." },
    status: { type: "string", enum: RUN_STATUSES, description: "For runs: a filter." },
    page: { type: "integer", minimum: 1, description: "For list and runs." },
  },
  required: ["action"],
};

const identities = new Map();

const command = () => process.env.AGENTBARN_WORKFLOW_COMMAND || "/usr/local/bin/agentbarn-workflow";

// A Bot's own channel account is named after the Bot; the main agent's is the default one.
const DEFAULT_ACCOUNT = "default";

// The agent a tool call or command is for: as OpenClaw resolved it, else from its session key, else from
// the channel account it arrived on, so a Bot's command never falls back to the main agent's identity.
function agentOf(ctx) {
  if (ctx?.agentId) return ctx.agentId;
  const scoped = /^agent:([^:]+):/.exec(ctx?.sessionKey ?? "");
  if (scoped) return scoped[1];
  const account = text(ctx?.accountId);
  return account && account !== DEFAULT_ACCOUNT ? account : MAIN_AGENT;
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

function commandEnv(own, conversation) {
  const inherited = Object.fromEntries(Object.entries(process.env).filter(([name]) => !CONVERSATION_ENV.test(name)));
  return { ...inherited, ...own, ...conversation };
}

function run(agent, argv, stdin, conversation, timeoutMs = COMMAND_TIMEOUT_MS) {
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
        env: commandEnv(own, conversation),
      });
    } catch {
      resolve({ ok: false, output: UNAVAILABLE });
      return;
    }
    // Our own timer rather than spawn's, which is left running when the command never starts.
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill();
    }, timeoutMs);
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
          : timedOut
            ? { ok: false, output: NO_ANSWER }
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
// are joined to their option (`--title=-v`), and ids follow `--`, so a value starting with a dash is
// never read as an option.
function argvFor(params) {
  const { action } = params;
  if (action === "list") return [["list", ...(params.archived === true ? ["--archived"] : []), ...pageOption(params.page)], ""];
  if (action === "show") {
    if (!params.workflow_id) return "show needs a workflow_id.";
    return [["show", "--", String(params.workflow_id)], ""];
  }
  if (action === "create") {
    if (!isObject(params.workflow)) return "create needs the workflow: a name and its steps.";
    const options = params.request_id ? [`--request-id=${params.request_id}`] : [];
    return [["create", ...options], JSON.stringify(params.workflow)];
  }
  if (action === "start") {
    if (!params.workflow_id) return "start needs a workflow_id.";
    const inputs = params.inputs ?? {};
    if (!isObject(inputs)) return "inputs must be an object of input key to value.";
    const options = [];
    for (const name of ["version_id", "title", "request_id"]) {
      if (params[name]) options.push(`--${name.replace("_", "-")}=${params[name]}`);
    }
    return [["start", ...options, "--", String(params.workflow_id)], JSON.stringify(inputs)];
  }
  if (action === "proposal" || action === "confirm") {
    if (!params.proposal_id) return `${action} needs a proposal_id.`;
    return [[action, "--", String(params.proposal_id)], ""];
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
    return [["run", "--", String(params.run_id)], ""];
  }
  if (action === "decide") {
    if (!params.run_id || !["approve", "changes", "reject"].includes(params.decision)) {
      return "decide needs a run_id and a decision: approve, changes or reject.";
    }
    return [["decide", `--decision=${params.decision}`, "--", String(params.run_id)], ""];
  }
  // The command names the person and conversation from the run, never from the model.
  if (action === "link") return [["link-slack"], ""];
  return `action must be one of: ${ACTIONS.join(", ")}.`;
}

const textResult = (value) => ({ content: [{ type: "text", text: JSON.stringify(value) }], details: value });

const text = (value) => (typeof value === "string" || typeof value === "number" ? String(value).trim() : "");

// A Slack id as Slack writes it, from OpenClaw's channel-scoped form (`U123` or `slack:U123`), so
// the grant request and `/agentbarn link` name a person the same way.
const slackId = (value) => text(value).split(":").pop().toUpperCase();

// How the command names the conversation this run answers; null when it has none. A Slack run
// names its channel, thread and the person it answers, from the inbound turn OpenClaw built it for.
function conversationOf(ctx) {
  const delivery = isObject(ctx?.deliveryContext) ? ctx.deliveryContext : {};
  if ((ctx?.messageChannel ?? delivery.channel) === SLACK) {
    const channel = slackId(ctx.nativeChannelId);
    const user = slackId(ctx.requesterSenderId);
    if (!channel || !user) return null;
    const thread = text(delivery.threadId);
    return {
      AGENTBARN_SLACK_CHANNEL: channel,
      AGENTBARN_SLACK_USER: user,
      ...(thread ? { AGENTBARN_SLACK_THREAD_TS: thread } : {}),
    };
  }
  const sessionKey = typeof ctx?.sessionKey === "string" ? ctx.sessionKey : "";
  return sessionKey.includes(CONVERSATION) ? { AGENTBARN_SESSION_KEY: sessionKey } : null;
}

async function executeTool(ctx, params) {
  const built = argvFor(isObject(params) ? params : {});
  if (typeof built === "string") return textResult({ error: built });
  const conversation = conversationOf(ctx);
  if (!conversation) return textResult({ error: NO_CONVERSATION });
  const [argv, stdin] = built;
  const { ok, output } = await run(agentOf(ctx), argv, stdin, conversation);
  if (!ok) return textResult({ error: output });
  try {
    return textResult(JSON.parse(output));
  } catch {
    return textResult({ result: output });
  }
}

// The Slack user who typed a command, from OpenClaw's channel-scoped sender id (`U123` or `slack:U123`).
function slackUser(ctx) {
  if (text(ctx?.channel).toLowerCase() !== SLACK) return null;
  const user = slackId(ctx?.senderId ?? ctx?.from);
  return SLACK_USER.test(user) ? user : null;
}

// `/agentbarn link`: Agent Barn sends the Slack user who typed it a link, in their own direct messages.
async function agentbarnCommand(ctx) {
  const user = slackUser(ctx);
  if (!user) return { text: SLACK_ONLY };
  if (text(ctx?.args).split(/\s+/).filter(Boolean).join(" ") !== "link") return { text: COMMAND_HELP };
  const { ok, output } = await run(agentOf(ctx), ["link-slack", `--user=${user}`], "", {}, LINK_TIMEOUT_MS);
  let reply = null;
  try {
    reply = ok ? JSON.parse(output)?.message : null;
  } catch {
    reply = null;
  }
  return { text: typeof reply === "string" && reply ? reply : LINK_FAILED };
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
        "`show` workflows, `create` a workflow and `start` a run as you, and follow runs with `runs` and `run`. " +
        "`create` and `start` only propose: Agent Barn shows the proposal in the conversation, and nothing happens " +
        "until the person confirms it themselves, on its card in Web Chat or by replying `confirm` in Slack, which " +
        "`confirm` passes on; `proposal` shows what became of one. In Slack, when the person replies to a run " +
        "waiting at an Approval step with approve, reject or changes, `decide` passes that on. Agent Barn reads " +
        "their replies itself. You cannot confirm or decide on your own, cancel or re-run: otherwise give the " +
        "person the proposal's `page_url` or the run's `run_page_url`. In Slack, when the person asks you to link " +
        "their Slack account to Agent Barn, `link` has Agent Barn send them a link in their direct messages with " +
        "you; tell them what it answers.",
      parameters: PARAMETERS,
      execute: (_toolCallId, params) => executeTool(ctx, params),
    }), { name: TOOL });
    // Slack delivers the command over the app's socket, so only a pod running the Slack app itself gets it.
    const native = (process.env.AGENTBARN_NATIVE_CHANNELS || "").split(",");
    if (native.includes(SLACK)) {
      api.registerCommand({
        name: COMMAND_NAME,
        description: "Link your Slack account to Agent Barn",
        channels: [SLACK],
        acceptsArgs: true,
        handler: agentbarnCommand,
      });
    }
  },
};
