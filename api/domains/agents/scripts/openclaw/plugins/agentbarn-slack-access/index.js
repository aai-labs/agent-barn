import { isAbortRequestText } from "openclaw/plugin-sdk/command-primitives-runtime";

const MAIN_AGENT = "main";
const DEFAULT_ACCOUNT = "default";
const ROOM_GATE = Symbol.for("agentbarn.slackBotRoomAccess");
const STATE = Symbol.for("agentbarn.slackAccessState");
const SLACK_API = "https://slack.com/api";
const LOOKUP_TIMEOUT_MS = 5000;
const MAX_TRACKED = 1000;
const REFUSAL_LOG_MS = 60 * 60 * 1000;
const SLACK_SESSION_AGENT = /^agent:([^:]+):slack:/;
const DROP_DISPATCH = { handled: true };
const DROP_REPLY = { handled: true, queuedFinal: false, counts: { tool: 0, block: 0, final: 0 } };

function remember(map, key, value) {
  if (map.size >= MAX_TRACKED) map.delete(map.keys().next().value);
  map.set(key, value);
}

function agentOfAccount(accountId) {
  return !accountId || accountId === DEFAULT_ACCOUNT ? MAIN_AGENT : accountId;
}

function admits(access, senderId) {
  if (access?.policy === "open") return true;
  return access?.policy === "allowlist" && access.allowed.has(senderId);
}

function isCommand(text) {
  const trimmed = String(text ?? "").trim();
  return trimmed.startsWith("/") || isAbortRequestText(trimmed);
}

function slackToken(agent) {
  return agent === MAIN_AGENT ? process.env.SLACK_BOT_TOKEN : undefined;
}

async function isBotUser(userId, token) {
  const response = await fetch(`${SLACK_API}/users.info?${new URLSearchParams({ user: userId })}`, {
    headers: { Authorization: `Bearer ${token}` },
    signal: AbortSignal.timeout(LOOKUP_TIMEOUT_MS),
  });
  const body = await response.json();
  if (!body.ok) throw new Error(body.error);
  return body.user?.is_bot === true;
}

export default {
  id: "agentbarn-slack-access",
  name: "Agent Barn Slack access",
  description: "Decide which Slack bots each agent answers",
  register(api) {
    const access = new Map(
      Object.entries(api.pluginConfig?.agents ?? {}).map(([agent, { policy, allowed }]) => [
        agent,
        { policy, allowed: new Set(allowed ?? []) },
      ]),
    );
    globalThis[STATE] ??= { admitted: new Map(), lookups: new Map(), refusalsLogged: new Map() };
    // "<agent> <sender>" -> true for bots the policy let in, or whether Slack says the sender is a bot;
    // "<agent> <sender> <channel>" -> when a refusal was last logged.
    const { admitted, lookups, refusalsLogged } = globalThis[STATE];

    const decide = (agent, senderId, channelId) => {
      if (admits(access.get(agent), senderId)) {
        remember(admitted, `${agent} ${senderId}`, true);
        return true;
      }
      const key = `${agent} ${senderId} ${channelId}`;
      const now = Date.now();
      if (now - (refusalsLogged.get(key) ?? 0) >= REFUSAL_LOG_MS) {
        remember(refusalsLogged, key, now);
        api.logger?.info?.(`agentbarn-slack-access: agent ${agent} refused bot ${senderId} in ${channelId}`);
      }
      return false;
    };

    const isBot = async (agent, senderId) => {
      const key = `${agent} ${senderId}`;
      if (admitted.has(key)) return true;
      if (lookups.has(key)) return lookups.get(key);
      const token = slackToken(agent);
      if (!token) return false;
      try {
        const bot = await isBotUser(senderId, token);
        remember(lookups, key, bot);
        return bot;
      } catch (error) {
        api.logger?.warn?.(`agentbarn-slack-access: agent ${agent} could not look up ${senderId}: ${error}`);
        return false;
      }
    };

    globalThis[ROOM_GATE] = ({ accountId, channelId, senderId }) => {
      try {
        return decide(agentOfAccount(accountId), senderId, channelId);
      } catch (error) {
        api.logger?.warn?.(`agentbarn-slack-access: room check failed: ${error}`);
        return false;
      }
    };

    api.on("before_dispatch", async (event, ctx) => {
      if (event.channel !== "slack" || !event.senderId) return undefined;
      const agent = agentOfAccount(ctx.accountId);
      try {
        if (!(await isBot(agent, event.senderId))) return undefined;
        if (!event.isGroup) return DROP_DISPATCH;
        if (!admitted.has(`${agent} ${event.senderId}`) && !decide(agent, event.senderId, ctx.conversationId)) {
          return DROP_DISPATCH;
        }
        return isCommand(event.content) ? DROP_DISPATCH : undefined;
      } catch (error) {
        api.logger?.warn?.(`agentbarn-slack-access: dispatch check failed: ${error}`);
        return DROP_DISPATCH;
      }
    });

    api.on("reply_dispatch", (event) => {
      const agent = SLACK_SESSION_AGENT.exec(event.sessionKey ?? "")?.[1];
      const ctx = event.ctx ?? {};
      if (!agent) return undefined;
      try {
        if (ctx.SenderIsBot !== true && !admitted.has(`${agent} ${ctx.SenderId}`)) return undefined;
        if (ctx.ChatType === "direct" || isCommand(ctx.BodyForCommands) || !admits(access.get(agent), ctx.SenderId)) {
          return DROP_REPLY;
        }
        return undefined;
      } catch (error) {
        api.logger?.warn?.(`agentbarn-slack-access: reply check failed: ${error}`);
        return DROP_REPLY;
      }
    });
  },
};
