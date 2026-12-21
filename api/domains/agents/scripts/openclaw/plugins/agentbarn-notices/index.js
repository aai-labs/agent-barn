const CONNECTION_SESSION = /(?:^|:)connection:/;
const CHAT_REQUEST_RUN = "chatcmpl_";
const RESUME_MESSAGE = "Your previous turn was interrupted by a gateway restart";
const TOOL = "agentbarn_progress";
const WEB_CHANNEL = "webchat";
const SIDE_SESSION = /(?:^|:)(?:cron|subagent):|:boot$/;
const MAX_TRACKED = 1000;
const MAX_UPDATES = 5;
const UPDATE_INTERVAL_MS = 600_000;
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

const resumesConnectionTurn = (event, ctx) =>
  CONNECTION_SESSION.test(ctx?.sessionKey ?? "") &&
  Boolean(ctx?.runId) &&
  !ctx.runId.startsWith(CHAT_REQUEST_RUN) &&
  (event?.cleanedBody ?? "").includes(RESUME_MESSAGE);

function startTurn(sessionKey, runId) {
  const turn = { runId, posts: 0, lastPost: 0 };
  turns.delete(sessionKey);
  turns.set(sessionKey, turn);
  if (turns.size > MAX_TRACKED) turns.delete(turns.keys().next().value);
  return turn;
}

async function postProgress(ctx, text, logger) {
  const sessionKey = ctx.sessionKey ?? "";
  if (ctx.messageChannel === WEB_CHANNEL || SIDE_SESSION.test(sessionKey)) return { error: NOT_NEEDED };
  if (!ctx.delivery) return { error: UNREACHABLE };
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
  return { success: true, note: `Posted. ${CARRY_ON}` };
}

export default {
  id: "agentbarn-notices",
  name: "Agent Barn notices",
  description: "Let the Agent post progress in chat apps, and end OpenClaw's own resume of an interrupted Connection turn",
  register(api) {
    api.registerTool(
      (ctx) => ({
        name: TOOL,
        label: "Agent Barn progress",
        description: DESCRIPTION,
        parameters: PARAMETERS,
        async execute(_toolCallId, params) {
          const result = await postProgress(ctx, String(params?.message ?? "").trim(), api.logger);
          return { content: [{ type: "text", text: JSON.stringify(result) }], details: result };
        },
      }),
      { name: TOOL },
    );
    api.on("before_agent_run", (_event, ctx) => {
      if (ctx?.sessionKey && ctx.runId && turns.get(ctx.sessionKey)?.runId !== ctx.runId) startTurn(ctx.sessionKey, ctx.runId);
      return undefined;
    });
    api.on("before_agent_reply", (event, ctx) => (resumesConnectionTurn(event, ctx) ? { handled: true } : undefined));
  },
};
