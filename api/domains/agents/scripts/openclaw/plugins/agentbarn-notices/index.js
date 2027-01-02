const CONNECTION_SESSION = /(?:^|:)connection:/;
const CHAT_REQUEST_RUN = "chatcmpl_";
const RESUME_MESSAGE = "Your previous turn was interrupted by a gateway restart";
const TOOL = "agentbarn_progress";
const WEB_CHANNEL = "webchat";
const TELEGRAM_CHANNEL = "telegram";
const CURRENT_CHANNEL = new Set(["", "last", "current"]);
const BUTTONS_POLICY = "agentbarn-telegram-buttons";
const SIDE_SESSION = /(?:^|:)(?:cron|subagent):|:boot$/;
const MAX_TRACKED = 1000;
const MAX_UPDATES = 5;
const UPDATE_INTERVAL_MS = 600_000;
const FILE_TOOLS = new Set(["write", "edit", "apply_patch"]);
const MAX_KEPT_GOING = 3;
const START_REMINDER_MS = 60_000;
const ROOM_EVENT_MARKER = "[OpenClaw room event]";
const START_REMINDER =
  "[Agent Barn] This work has taken over a minute and you have not told the chat about it. Unless you are about to " +
  `finish, post one start message with ${TOOL} now, saying what you are doing. Then carry on.`;
const UPDATE_REMINDER =
  "[Agent Barn] It is over 10 minutes since your last message in the chat. If there is real news, post one update " +
  `with ${TOOL}. Then carry on.`;
const CARRY_ON = "Carry on with the work and give the result in your final reply.";
const NOT_NEEDED = `Not needed here. ${CARRY_ON}`;
const UNREACHABLE = `Updates can't be posted in this chat. ${CARRY_ON}`;
const NOTHING_TO_POST = `There is nothing to post. ${CARRY_ON}`;
const NOT_POSTED = `The message was not posted. ${CARRY_ON}`;
const TOO_SOON = `Not posted: updates must be at least 10 minutes apart. ${CARRY_ON}`;
const NO_UPDATES_LEFT = `Not posted: this request already has its 5 updates. ${CARRY_ON}`;
const DESCRIPTION =
  "Post a short progress message in the chat you are answering. If the work will take more " +
  "than about a minute, post one start message first, saying what you will do. After that, " +
  "post only when there is real news, such as a finished step or a problem: at most one " +
  "update every 10 minutes and 5 in total. Use one or two plain sentences. Give the result, " +
  "with its link, in your final reply, not here. Skip this for quick requests.";
const PARAMETERS = {
  type: "object",
  properties: { message: { type: "string", description: "The message to post." } },
  required: ["message"],
};

const turns = new Map();
const reachable = new Map();
// runId -> how many results that changed no file the turn was kept going after
const keptGoing = new Map();

const resumesConnectionTurn = (event, ctx) =>
  CONNECTION_SESSION.test(ctx?.sessionKey ?? "") &&
  Boolean(ctx?.runId) &&
  !ctx.runId.startsWith(CHAT_REQUEST_RUN) &&
  (event?.cleanedBody ?? "").includes(RESUME_MESSAGE);

function remember(map, key, value) {
  map.delete(key);
  map.set(key, value);
  if (map.size > MAX_TRACKED) map.delete(map.keys().next().value);
}

function startTurn(sessionKey, runId, listening = false) {
  const turn = { runId, listening, posts: 0, lastPost: 0, started: Date.now(), reminded: false };
  remember(turns, sessionKey, turn);
  return turn;
}

const refusal = (ctx) => {
  if (ctx.messageChannel === WEB_CHANNEL || SIDE_SESSION.test(ctx.sessionKey ?? "")) return NOT_NEEDED;
  return ctx.delivery ? undefined : UNREACHABLE;
};

function messageText(message) {
  const content = message?.content;
  if (typeof content === "string") return content;
  return Array.isArray(content) ? content.map((part) => part?.text ?? "").join("\n") : "";
}

function dueReminder(turn) {
  if (!turn || turn.listening || turn.reminded || turn.posts > MAX_UPDATES) return undefined;
  const now = Date.now();
  if (!turn.posts) return now - turn.started >= START_REMINDER_MS ? START_REMINDER : undefined;
  return now - turn.lastPost >= UPDATE_INTERVAL_MS ? UPDATE_REMINDER : undefined;
}

function remind(event, ctx) {
  const sessionKey = ctx.sessionKey ?? "";
  if (event.toolName === TOOL || !reachable.get(sessionKey)) return undefined;
  const turn = turns.get(sessionKey);
  const reminder = dueReminder(turn);
  if (!reminder) return undefined;
  turn.reminded = true;
  const content = [...(event.result?.content ?? []), { type: "text", text: reminder }];
  return { result: { ...event.result, content } };
}

const changedNothing = ({ toolName, isError, result }) => {
  if (isError || !FILE_TOOLS.has(toolName)) return false;
  if (toolName !== "apply_patch") return result?.details?.changed === false;
  const files = Object.values(result?.details?.summary ?? {});
  return files.length > 0 && files.every((paths) => Array.isArray(paths) && paths.length === 0);
};

// OpenClaw ends the turn, without a reply, after a file tool that changed nothing. Let the model
// answer instead. OpenClaw's stop also breaks a model repeating the call, so it stands past the limit.
function keepGoing(event, ctx) {
  if (!ctx.runId || !changedNothing(event)) return undefined;
  const count = keptGoing.get(ctx.runId) ?? 0;
  if (count >= MAX_KEPT_GOING) return undefined;
  remember(keptGoing, ctx.runId, count + 1);
  return { result: { ...event.result, terminate: false } };
}

async function postProgress(ctx, text, logger) {
  const sessionKey = ctx.sessionKey ?? "";
  const refused = refusal(ctx);
  if (refused) return { error: refused };
  if (!text) return { error: NOTHING_TO_POST };
  const turn = turns.get(sessionKey) ?? startTurn(sessionKey);
  if (turn.posts > MAX_UPDATES) return { error: NO_UPDATES_LEFT };
  const now = Date.now();
  if (turn.posts && now - turn.lastPost < UPDATE_INTERVAL_MS) return { error: TOO_SOON };
  const previous = turn.lastPost;
  turn.posts += 1;
  turn.lastPost = now;
  try {
    await ctx.delivery.send({ text });
  } catch (error) {
    turn.posts -= 1;
    turn.lastPost = previous;
    logger?.warn?.(`agentbarn-notices could not post a progress message: ${error}`);
    return { error: NOT_POSTED };
  }
  turn.reminded = false;
  return { success: true, note: `Posted. ${CARRY_ON}` };
}

function plainControl(control) {
  if (control?.action?.type !== "callback") return control;
  const { action, ...rest } = control;
  return { ...rest, value: action.value };
}

function plainBlock(block) {
  const plain = { ...block };
  for (const key of ["buttons", "options"]) if (Array.isArray(block?.[key])) plain[key] = block[key].map(plainControl);
  return plain;
}

function sendPlainTelegramButtons({ params }, ctx) {
  const named = String(params.channel ?? "").trim().toLowerCase();
  const channel = CURRENT_CHANNEL.has(named) ? ctx.requester?.channel : named;
  const blocks = params.presentation?.blocks;
  if (channel !== TELEGRAM_CHANNEL || !Array.isArray(blocks)) return undefined;
  return { params: { ...params, presentation: { ...params.presentation, blocks: blocks.map(plainBlock) } } };
}

export default {
  id: "agentbarn-notices",
  name: "Agent Barn notices",
  description: "Let the Agent post progress in chat apps, reply after a file tool that changed nothing, make its Telegram buttons answer it, and end OpenClaw's own resume of an interrupted Connection turn",
  register(api) {
    api.registerTool(
      (ctx) => {
        remember(reachable, ctx.sessionKey ?? "", !refusal(ctx));
        return {
          name: TOOL,
          label: "Agent Barn progress",
          description: DESCRIPTION,
          parameters: PARAMETERS,
          async execute(_toolCallId, params) {
            const result = await postProgress(ctx, String(params?.message ?? "").trim(), api.logger);
            return { content: [{ type: "text", text: JSON.stringify(result) }], details: result };
          },
        };
      },
      { name: TOOL },
    );
    api.registerTrustedToolPolicy({
      id: BUTTONS_POLICY,
      description: "Send the Agent's Telegram buttons so that a press reaches the Agent",
      matcher: ["message"],
      evaluate: sendPlainTelegramButtons,
    });
    api.on("before_agent_run", (event, ctx) => {
      if (!ctx?.sessionKey || !ctx.runId || turns.get(ctx.sessionKey)?.runId === ctx.runId) return undefined;
      startTurn(ctx.sessionKey, ctx.runId, messageText(event?.messages?.at(-1)).includes(ROOM_EVENT_MARKER));
      return undefined;
    });
    // A scheduled job with its own lasting session has the same run ID every time.
    api.on("agent_end", (_event, ctx) => {
      keptGoing.delete(ctx?.runId);
    });
    api.registerAgentToolResultMiddleware(keepGoing, { runtimes: ["openclaw"] });
    api.registerAgentToolResultMiddleware(remind, { runtimes: ["openclaw"] });
    api.on("before_agent_reply", (event, ctx) => (resumesConnectionTurn(event, ctx) ? { handled: true } : undefined));
  },
};
