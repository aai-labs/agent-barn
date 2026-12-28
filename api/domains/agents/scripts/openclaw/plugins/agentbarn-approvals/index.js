import { randomBytes } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const MODE_OFF = "off";
const MODE_AUTO = "auto";
const MODE_MANUAL = "manual";
const MAIN_AGENT = "main";
const SESSION_AGENT = /^agent:([^:]+):/;
const HOME = process.env.HOME || "/home/node";
const STATE_DIR = path.join(HOME, ".openclaw");
const PAUSED_JOBS_FILE = path.join(STATE_DIR, "agentbarn-approvals", "paused-jobs.json");
const UNCHECKED_JOBS = Symbol.for("agentbarn.uncheckedJobs");
const SECRET_ROOT = process.env.BOT_SECRET_ROOT || "/run/agentbarn/bots";
const AGENT_NAME = /^[A-Za-z0-9-]+$/;
const ROOM_EVENT_MARKER = "[OpenClaw room event]";
const WEB_CHANNEL = "webchat";
const CHECK_TIMEOUT_MS = 10_000;
const ASK_WINDOW_MS = 300_000;
const ANSWER_GRACE_MS = 5_000;
const HOOK_TIMEOUT_MS = ASK_WINDOW_MS + 30_000;
const ASK_PORT = Number(process.env.AGENTBARN_LIVE_PORT || 8083);
const ADAPTER_APPROVAL_PATH = "/approval";
const STEP_PORT = Number(process.env.AGENT_TRIGGER_PORT || 8082);
const STEP_APPROVAL_PATH = "/agent-triggers/v1/workflow-steps/approvals";
const STEP_SESSION = /(?:^|:)workflow-[0-9a-f-]{36}$/;
const SUB_AGENT_SESSION = ":subagent:";
const BUTTON_CHANNELS = ["telegram", "slack", "discord"];
const TEAMS = "msteams";
const WHATSAPP = "whatsapp";
const CHAT_CHANNELS = [...BUTTON_CHANNELS, TEAMS, WHATSAPP];
const HOLDS_LATER_MESSAGES = ["discord", TEAMS, WHATSAPP];
const OPENCLAW_REPLY_ORDER = Symbol.for("openclaw.foregroundReplyFences");
const WHATSAPP_GROUP = /:whatsapp:group:([^:]+)/;
const REPLY_COUNTS_AS_MENTION = ["discord", WHATSAPP];
const SLACK_SENDER_CHECK = Symbol.for("agentbarn.slackSenderIsPerson");
const AFTER_OTHER_PLUGINS = -100;
const BUTTON_NAMESPACE = "agentbarn-approval";
const QUESTION_ID_BYTES = 9;
const CHOICES = {
  once: { label: "Allow once", style: "success", words: "approve", done: "Allowed once" },
  session: {
    label: "Allow for this conversation",
    words: "allow for this conversation",
    done: "Allowed for this conversation",
  },
  deny: { label: "Deny", style: "danger", words: "deny", done: "Denied" },
};
const MENTION = /<@!?[^>]+>|(?:^|\s)@\S+/g;
const CHAT_MARKUP = /<(?=\S)/g;
const MAX_SHOWN_CHARS = 1_500;
const MAX_SHOWN_DETAIL_CHARS = 500;
const HIDDEN_CHARS = /[^\P{C}\n\t]|[\p{Zl}\p{Zp}]/gu;
const QUESTION_TITLE = "This command needs approval:";
const NOT_ACTIVE = "That approval is no longer active.";
const SLACK_LISTED_ONLY =
  "Only people who may message me directly can use the buttons. Everyone else can mention me with their answer.";
const NO_CHAT_APPROVAL =
  "Tell the user that a reply or /approve can't approve it, and don't ask for either. Someone who manages this Agent can change its command approval setting.";
const MAX_COMMAND_CHARS = 8_000;
const PIECE_CHARS = 8_000;
const PIECE_OVERLAP = 1_000;
const MAX_REQUEST_CHARS = 8_000;
const MAX_WORKDIR_CHARS = 1_000;
const MAX_TRACKED_RUNS = 1_000;
const MAX_ALLOWED_CONVERSATIONS = 1_000;
const MAX_ROUTES = 1_000;
const FILE_TOOLS = ["write", "edit", "apply_patch"];
const SCHEDULE_TOOLS = ["automations", "cron"];
const PATCH_PATH = /^\s*\*\*\* (?:Add File|Delete File|Update File|Move to):\s*(.+?)\s*$/gm;
const UNCHECKED_KINDS = new Set(["stream", "on-exit", "command"]);
const QUIET_ACTIONS = {
  process: new Set(["list", "poll", "log", "kill", "clear", "remove"]),
  terminal: new Set(["list", "read", "resize", "close"]),
};

const GAP = "[^\\S\\n]";
const SHELL_WORD = "if|then|elif|else|do|while|until|!|\\{";
const ASSIGNMENT = "\\w+=\\S*";
const WRAPPER = `(?:(?!-)[^\\s=]*/)?(?:sudo|env|exec|nohup|setsid|time|command|builtin)(?:${GAP}+-(?:[ug]${GAP}+\\S+|(?![ug]${GAP})\\S+))*`;
const COMMAND_START = `(?:^|[\\n\`]|\\$\\()${GAP}*(?:(?:${SHELL_WORD}|${ASSIGNMENT}|${WRAPPER})${GAP}+)*(?:/(?:usr/)?s?bin/)?`;
const RM = `${COMMAND_START}rm\\s+(-[^\\s]*\\s+)*`;
const RAW_DISK = "/dev/(sd|nvme|hd|mmcblk|vd|xvd)[a-z0-9]*";
const SYSTEM_DIRS = ["home", "root", "etc", "usr", "var", "bin", "sbin", "boot", "lib"]
  .map((name) => `/${name}(?:/\\**)?`)
  .join("|");
const HOME_DIR = `(?:~|\\$\\{?HOME\\}?|${HOME.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`;

function rmTarget(target) {
  return `(?:["'](?:${target})["']|(?:${target})(?:\\s|$|[)\`;|&]))`;
}

const ALWAYS_BLOCKED = [
  [`${RM}${rmTarget("/(?:(?:\\.\\.?)?/)*(?:\\.\\.?)?\\**|/ \\*")}`, "it deletes the whole filesystem"],
  [`${RM}${rmTarget(SYSTEM_DIRS)}`, "it deletes a system folder"],
  [`${RM}(?:${rmTarget(`${HOME_DIR}(?:/?|/\\*)?`)}|["']${HOME_DIR}["']/\\**(?:\\s|$))`, "it deletes the home folder"],
  ["\\bmkfs(\\.[a-z0-9]+)?\\b", "it formats a disk"],
  [`\\bdd\\b[^\\n]*\\bof=${RAW_DISK}`, "it overwrites a disk"],
  [`>\\s*${RAW_DISK}\\b`, "it overwrites a disk"],
  [":\\(\\s*\\)\\s*\\{\\s*:\\s*\\|\\s*:\\s*&\\s*\\}\\s*;\\s*:", "it is a fork bomb"],
  ["\\bkill\\s+(-[^\\s]+\\s+)*-1\\b", "it stops every process"],
  [`${COMMAND_START}(shutdown|reboot|halt|poweroff)\\b`, "it shuts the machine down"],
  [`${COMMAND_START}(init|telinit)\\s+[06]\\b`, "it shuts the machine down"],
  [`${COMMAND_START}systemctl\\s+(poweroff|reboot|halt|kexec)\\b`, "it shuts the machine down"],
].map(([pattern, reason]) => [new RegExp(pattern, "is"), reason]);
const SHELL_CALL =
  /\b(?:ba|da|z|k)?sh\s+((?:[-+]\w*o\s+\w+\s+|-\S+\s+)*)(?=(?:'([^']*)'|"((?:[^"\\]|\\.)*)")?)/gis;
const ENDS_IN_COMMAND_FLAG = /(?:^|\s)-\w*c\s+$/i;

const OPENCLAW_CLI =
  /(?:^|[\s/"'])openclaw(?:\.mjs)?["']?\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*(?:config|configure|plugins?|automations|cron|gateway|daemon|hooks|doctor|setup|onboard|reset|uninstall|update|approvals)\b/i;
const OPENCLAW_FILES =
  /openclaw\.json|local-plugins|agentbarn-approvals|OPENCLAW_GATEWAY_TOKEN|:18789\b|\.openclaw(?!\/+(?:workspace(?:-[\w-]+)?|media)(?![\w.-]))|\.openclaw\/\S*\/\.\./i;

const runs = new Map();
const allowedConversations = new Set();
const routes = new Map();
const questions = new Map();

function markCommandStarts(command) {
  let quote = "";
  let marked = "";
  let wordStarts = true;
  for (let index = 0; index < command.length; index += 1) {
    const char = command[index];
    const startsWord = wordStarts;
    wordStarts = !quote && /[\s;|&()]/.test(char);
    if (char === "\\" && quote !== "'") {
      marked += char + (command[index + 1] ?? "");
      index += 1;
    } else if (quote) {
      if (char === quote) quote = "";
      marked += char === "\n" ? " " : char;
    } else if (char === "#" && startsWord) {
      const end = command.indexOf("\n", index);
      if (end < 0) break;
      index = end - 1;
      wordStarts = true;
    } else if (char === "'" || char === '"') {
      quote = char;
      marked += char;
    } else {
      const starts = ";|&".includes(char) || ("({".includes(char) && command[index - 1] !== "$");
      marked += starts ? `${char}\n` : char;
    }
  }
  return marked;
}

function unescaped(command) {
  return command
    .replace(/\\([^\n])/g, "$1")
    .replace(/''|""/g, "")
    .replace(/\$\{IFS\b[^}]*\}|\$IFS\b/g, " ");
}

function shellPayloads(command) {
  return [...command.matchAll(SHELL_CALL)]
    .filter(([, flags]) => ENDS_IN_COMMAND_FLAG.test(flags))
    .map(([, , single, double]) => single ?? double ?? "");
}

function readingsOf(command) {
  const joined = command.replace(/\0/g, "").normalize("NFKC").replace(/\\\r?\n/g, "");
  return [joined, ...shellPayloads(joined)].flatMap((text) => piecesOf(unescaped(markCommandStarts(text))));
}

function piecesOf(reading) {
  const pieces = [];
  let start = 0;
  let end;
  do {
    end = start + PIECE_CHARS;
    pieces.push(`${start > 0 ? "_" : ""}${reading.slice(start, end)}${end < reading.length ? "_" : ""}`);
    start = end - PIECE_OVERLAP;
  } while (end < reading.length);
  return pieces;
}

function alwaysBlockedReason(readings) {
  return ALWAYS_BLOCKED.find(([pattern]) => readings.some((reading) => pattern.test(reading)))?.[1];
}

function agentOf(ctx) {
  return ctx?.agentId || SESSION_AGENT.exec(ctx?.sessionKey ?? "")?.[1];
}

function refused(blockReason) {
  return { block: true, blockReason };
}

function secretValue(agent, name) {
  try {
    return fs.readFileSync(path.join(SECRET_ROOT, agent, name), "utf8").trim();
  } catch {
    return "";
  }
}

function identityOf(agent) {
  if (agent === MAIN_AGENT) return { agentId: process.env.AGENT_ID, key: process.env.INGEST_API_KEY };
  if (!AGENT_NAME.test(agent) || secretValue(agent, "AGENT_ID") !== agent) return {};
  return { agentId: agent, key: secretValue(agent, "INGEST_API_KEY") };
}

function messageText(message) {
  const content = message?.content;
  if (typeof content === "string") return content;
  return Array.isArray(content) ? content.map((part) => part?.text ?? "").join("\n") : "";
}

function rememberRun(event, ctx) {
  const runId = ctx?.runId ?? event?.runId;
  if (!runId) return;
  runs.delete(runId);
  runs.set(runId, {
    request: String(event.prompt ?? "").slice(-MAX_REQUEST_CHARS),
    roomEvent: messageText(event.messages?.at(-1)).includes(ROOM_EVENT_MARKER),
  });
  if (runs.size > MAX_TRACKED_RUNS) runs.delete(runs.keys().next().value);
}

function someoneCanAnswer(requester, run, sessionKey) {
  if (sessionKey?.includes(SUB_AGENT_SESSION)) return false;
  if (requester?.channel === WEB_CHANNEL) return true;
  return Boolean(requester?.channel && requester.senderId && !run?.roomEvent);
}

function changesHowItRuns(params) {
  return (
    Object.keys(params.env ?? {}).length > 0 ||
    Boolean(params.elevated || params.node) ||
    params.host === "node"
  );
}

async function verdictOn(params, agent, request, signal, log) {
  const url = (process.env.INGEST_URL || "").replace(/\/+$/, "");
  const workdir = String(params.workdir ?? "");
  if (params.command.length > MAX_COMMAND_CHARS || workdir.length > MAX_WORKDIR_CHARS) return "ask";
  if (!url || changesHowItRuns(params)) return "ask";
  const { agentId, key } = identityOf(agent);
  if (!agentId || !key) return "ask";
  try {
    const timeout = AbortSignal.timeout(CHECK_TIMEOUT_MS);
    const response = await fetch(`${url}/agents/${agentId}/command-check`, {
      method: "POST",
      headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
      body: JSON.stringify({ command: params.command, request, workdir }),
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return (await response.json()).verdict;
  } catch (error) {
    log?.warn?.(`agentbarn-approvals could not check a command: ${error}`);
    return "ask";
  }
}

function forgetWindow(event, ctx) {
  const run = runs.get(ctx?.runId ?? event?.runId);
  if (run) run.askUntil = undefined;
}

function askUntil(run) {
  const until = run?.askUntil ?? Date.now() + ASK_WINDOW_MS;
  if (run) run.askUntil = until;
  return until;
}

function commandDetails(params) {
  const names = Object.keys(params.env ?? {});
  return [
    params.elevated && "Runs with elevated rights",
    (params.node || params.host === "node") && `Runs on: ${params.node ?? "a node"}`,
    params.workdir && `Folder: ${params.workdir}`,
    names.length > 0 && `Sets: ${names.join(", ")}`,
  ].filter(Boolean);
}

function describeCommand(params) {
  const details = commandDetails(params);
  if (details.length === 0) return shorten(visible(params.command), MAX_SHOWN_CHARS);
  const shownDetails = shorten(visible(details.join("\n")), MAX_SHOWN_DETAIL_CHARS);
  return `${shorten(visible(params.command), MAX_SHOWN_CHARS - MAX_SHOWN_DETAIL_CHARS)}\n${shownDetails}`;
}

function describeInput(tool, params) {
  const { action, sessionId, ...input } = params;
  return visible(`Type into an open shell (${tool} ${action}):\n${JSON.stringify(input)}`);
}

function postQuestion({ port, path: route, headers }, question, signal) {
  const body = JSON.stringify(question);
  return new Promise((resolve, reject) => {
    const request = http.request(
      {
        host: "127.0.0.1",
        port,
        method: "POST",
        path: route,
        headers: { ...headers, "content-type": "application/json", "content-length": Buffer.byteLength(body) },
        signal,
      },
      (response) => {
        let text = "";
        response.setEncoding("utf8");
        response.on("data", (chunk) => (text += chunk));
        response.on("error", reject);
        response.on("end", () => resolve({ status: response.statusCode, text }));
      },
    );
    request.on("error", reject);
    request.end(body);
  });
}

function rememberConversation(sessionKey) {
  allowedConversations.add(sessionKey);
  if (allowedConversations.size > MAX_ALLOWED_CONVERSATIONS) {
    allowedConversations.delete(allowedConversations.values().next().value);
  }
}

function routeOf(sessionKey) {
  const route = routes.get(sessionKey) ?? {};
  routes.delete(sessionKey);
  routes.set(sessionKey, route);
  if (routes.size > MAX_ROUTES) routes.delete(routes.keys().next().value);
  return route;
}

function rememberThread(event, ctx) {
  const sessionKey = event.sessionKey ?? ctx?.sessionKey;
  if (sessionKey && !questionIn(sessionKey)) routeOf(sessionKey).threadId = event.threadId;
}

function questionIn(sessionKey) {
  return [...questions.values()].find((question) => question.sessionKey === sessionKey);
}

function typedAnswers(choices) {
  return choices.map((choice) => CHOICES[choice].words).join(", ");
}

function channelSetting(config, channel, accountId, name) {
  const settings = config?.channels?.[channel];
  return settings?.accounts?.[accountId]?.[name] ?? settings?.[name];
}

async function mayAnswer(event, ctx, config) {
  if (!event.senderId) return false;
  if ((event.channel ?? ctx?.channelId) !== "slack") return true;
  if (!channelSetting(config, "slack", ctx?.accountId, "allowBots")) return true;
  return (await globalThis[SLACK_SENDER_CHECK]?.({ accountId: ctx?.accountId, senderId: event.senderId })) === true;
}

function teamsPress(content) {
  try {
    const { value } = JSON.parse(content);
    const [namespace, id, choice] = value.split(":");
    return namespace === BUTTON_NAMESPACE ? { id, choice } : undefined;
  } catch {
    return undefined;
  }
}

function tell(runtime, route, text, log) {
  sendToChat(runtime, route, { text }).catch((error) =>
    log?.warn?.(`agentbarn-approvals could not send a note about a question: ${error}`),
  );
}

function chatTarget(channel, sessionKey, event, ctx) {
  if (channel !== WHATSAPP) return ctx?.conversationId;
  return event.isGroup ? WHATSAPP_GROUP.exec(sessionKey)?.[1] : event.senderId;
}

function letAnswersThrough({ channel }, sessionKey) {
  const tails = globalThis[OPENCLAW_REPLY_ORDER]?.tails;
  if (!HOLDS_LATER_MESSAGES.includes(channel) || !(tails instanceof Map)) return;
  for (const key of tails.keys()) {
    const [, heldChannel, , heldSession] = JSON.parse(key);
    if (heldChannel === channel && heldSession === sessionKey) tails.delete(key);
  }
}

async function readMessage(event, ctx, runtime, log) {
  const sessionKey = event.sessionKey ?? ctx?.sessionKey;
  const channel = event.channel ?? ctx?.channelId;
  if (!sessionKey || !CHAT_CHANNELS.includes(channel)) return undefined;
  const here = {
    channel,
    to: chatTarget(channel, sessionKey, event, ctx),
    accountId: ctx?.accountId,
    isGroup: Boolean(event.isGroup),
  };
  const press = channel === TEAMS && teamsPress(event.content);
  if (press) {
    const pressed = questions.get(press.id);
    const answered = event.senderId && pressed?.sessionKey === sessionKey && pressed.choices.includes(press.choice);
    if (answered) pressed.answer(press.choice);
    const text = answered ? CHOICES[press.choice].done : NOT_ACTIVE;
    tell(runtime, answered ? pressed.route : { ...routes.get(sessionKey), ...here }, text, log);
    return { handled: true };
  }
  const question = questionIn(sessionKey);
  if (question && (await mayAnswer(event, ctx, runtime.config.current()))) {
    const words = String(event.content ?? "").replace(MENTION, " ").replace(/\s+/g, " ").trim().replace(/[.!,]+$/, "");
    const choice = question.choices.find((offered) => CHOICES[offered].words === words.toLowerCase());
    if (choice) {
      question.answer(choice);
      return { handled: true };
    }
    if (!event.isGroup || HOLDS_LATER_MESSAGES.includes(channel)) {
      const text = `A command is waiting. Please ${answerWith(question.route)} one of: ${typedAnswers(question.choices)}`;
      if (!event.isGroup || !question.told.has(event.senderId)) tell(runtime, question.route, text, log);
      question.told.add(event.senderId);
      return { handled: true };
    }
  }
  Object.assign(routeOf(sessionKey), here);
  return undefined;
}

async function readPress(channel, press, log) {
  const [id, choice] = String((press.callback ?? press.interaction)?.payload ?? "").split(":");
  const question = questions.get(id);
  const answered =
    question?.route.channel === channel && question.route.accountId === press.accountId && question.choices.includes(choice);
  if (answered) question.answer(choice);
  try {
    if (!answered) await press.respond.reply({ text: NOT_ACTIVE });
    else await showDecision(channel, press.respond, `${CHOICES[choice].done}:\n${defuse(question.shown)}`);
  } catch (error) {
    log?.warn?.(`agentbarn-approvals could not update a question: ${error}`);
  }
  return { handled: true };
}

function showDecision(channel, respond, text) {
  if (channel === "telegram") return respond.editMessage({ text, buttons: [] });
  if (channel === "discord") return respond.reply({ text: text.split(":", 1)[0], ephemeral: false });
  const escaped = text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  return respond.editMessage({ text: escaped, blocks: [] });
}

function defuse(text) {
  return text.replaceAll("```", "`\u200b``").replace(CHAT_MARKUP, "<\u200b");
}

function visible(text) {
  return text.replace(HIDDEN_CHARS, (char) => `\\u{${char.codePointAt(0).toString(16)}}`);
}

function shorten(shown, limit) {
  if (shown.length <= limit) return shown;
  return `${shown.slice(0, limit)}\n[${shown.length - limit} more characters not shown]`;
}

function onlyListedCanPress(route, config) {
  if (route.channel !== "slack" || !route.isGroup) return false;
  const allowed = channelSetting(config, "slack", route.accountId, "allowFrom") ?? [];
  return allowed.length > 0 && !allowed.includes("*");
}

function answerWith({ channel, isGroup }) {
  if (!isGroup) return "reply with";
  return REPLY_COUNTS_AS_MENTION.includes(channel) ? "reply to this message with" : "mention me with";
}

function howToAnswer(choices, minutes, route, config) {
  const start = route.channel === WHATSAPP ? "To answer," : "Press a button, or";
  const answer = `${start} ${answerWith(route)} one of: ${typedAnswers(choices)}.`;
  const limit = `It won't run without an answer within ${minutes} ${minutes === 1 ? "minute" : "minutes"}.`;
  return [`${answer} ${limit}`, onlyListedCanPress(route, config) && SLACK_LISTED_ONLY].filter(Boolean).join("\n");
}

function teamsCard(id, shown, instructions, choices) {
  return {
    type: "AdaptiveCard",
    version: "1.4",
    body: [
      { type: "TextBlock", text: QUESTION_TITLE, wrap: true },
      ...shown.split("\n").map((line) => ({
        type: "RichTextBlock",
        spacing: "None",
        inlines: [{ type: "TextRun", text: line || " ", fontType: "Monospace" }],
      })),
      { type: "TextBlock", text: instructions, wrap: true },
    ],
    actions: choices.map((choice) => ({
      type: "Action.Submit",
      title: CHOICES[choice].label,
      data: { value: `${BUTTON_NAMESPACE}:${id}:${choice}`, label: CHOICES[choice].label },
    })),
  };
}

async function sendQuestion(runtime, route, id, shown, instructions, choices) {
  if (route.channel === TEAMS) {
    const presentationCard = teamsCard(id, shown, instructions, choices);
    await sendToChat(runtime, route, { text: QUESTION_TITLE, channelData: { msteams: { presentationCard } } });
    return;
  }
  const code = `${QUESTION_TITLE}\n\`\`\`\n${defuse(shown)}\n\`\`\``;
  const text = `${code}\n${instructions}`;
  if (route.channel === WHATSAPP) {
    await sendToChat(runtime, route, { text: `${code}\n\n${instructions}` });
    return;
  }
  const buttons = choices.map((choice) => ({
    label: CHOICES[choice].label,
    action: { type: "callback", value: `${BUTTON_NAMESPACE}:${id}:${choice}` },
    ...(CHOICES[choice].style && { style: CHOICES[choice].style }),
    reusable: true,
  }));
  await sendToChat(runtime, route, { text, presentation: { blocks: [{ type: "buttons", buttons }] } });
}

async function sendToChat(runtime, route, given) {
  const { channel, to, accountId, threadId } = route;
  const prefix = channel === WHATSAPP && channelSetting(runtime.config.current(), channel, accountId, "responsePrefix");
  const payload = prefix ? { ...given, text: `${prefix} ${given.text}` } : given;
  const adapter = await runtime.channel.outbound.loadAdapter(channel);
  const target = { cfg: runtime.config.current(), to, text: payload.text, accountId, threadId, payload };
  const { presentation } = payload;
  const rendered = presentation && (await adapter.renderPresentation({ payload, presentation, ctx: target }));
  await adapter.sendPayload({ ...target, payload: rendered ?? payload });
}

async function askInChat(runtime, sessionKey, shown, choices, remaining, signal) {
  const route = { ...routes.get(sessionKey) };
  if (!route.to) return { nowhere: true };
  const id = randomBytes(QUESTION_ID_BYTES).toString("base64url");
  let answer;
  const answered = new Promise((resolve) => (answer = resolve));
  const giveUp = () => answer(undefined);
  const timer = setTimeout(giveUp, remaining);
  signal?.addEventListener("abort", giveUp, { once: true });
  questions.set(id, { sessionKey, route, choices, shown, answer, told: new Set() });
  try {
    const minutes = Math.max(1, Math.round(remaining / 60_000));
    const instructions = howToAnswer(choices, minutes, route, runtime.config.current());
    letAnswersThrough(route, sessionKey);
    await sendQuestion(runtime, route, id, shown, instructions, choices);
    const choice = signal?.aborted ? undefined : await answered;
    signal?.throwIfAborted();
    return { choice };
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", giveUp);
    questions.delete(id);
  }
}

async function askInPod(place, question, remaining, signal) {
  const timeout = AbortSignal.timeout(remaining + ANSWER_GRACE_MS);
  try {
    const answer = await postQuestion(place, question, signal ? AbortSignal.any([signal, timeout]) : timeout);
    if (answer.status === 404) return { nowhere: true };
    if (answer.status !== 200) throw new Error(`HTTP ${answer.status}`);
    return { choice: JSON.parse(answer.text).choice };
  } catch (error) {
    if (timeout.aborted) return {};
    throw error;
  }
}

function askThroughAdapter(port, sessionKey, shown, choices, remaining, signal) {
  const question = { session_key: sessionKey, command: shown, choices, timeout_ms: remaining };
  return askInPod({ port, path: ADAPTER_APPROVAL_PATH }, question, remaining, signal);
}

function askThroughStep(port, ctx, exact, remaining) {
  const headers = { authorization: `Bearer ${process.env.OPENCLAW_GATEWAY_TOKEN}` };
  const question = {
    session_key: ctx.sessionKey,
    run_id: ctx.runId ?? ctx.sessionKey,
    command: exact,
    age_seconds: (ASK_WINDOW_MS - remaining) / 1_000,
  };
  return askInPod({ port, path: STEP_APPROVAL_PATH, headers }, question, remaining, ctx.abortSignal);
}

async function askPerson({ shown, exact, mode, ports, run, until, ctx, runtime, log }) {
  const sessionKey = ctx?.sessionKey;
  const channel = ctx.requester.channel;
  const step = channel === WEB_CHANNEL && STEP_SESSION.test(sessionKey ?? "");
  const manual = mode === MODE_MANUAL && !step;
  if (manual && allowedConversations.has(sessionKey)) return undefined;
  const notHere = refused(`It was not run: it needs approval, and this Agent can't ask for it here. ${NO_CHAT_APPROVAL}`);
  if (!sessionKey || (channel !== WEB_CHANNEL && !CHAT_CHANNELS.includes(channel))) return notHere;
  const noAnswer = refused(
    "It was not run: it needs approval, and nobody answered in time. Tell the user, and try again only if they ask.",
  );
  const notAsked = refused("It was not run: it needs approval, which could not be asked for. Tell the user.");
  const remaining = until - Date.now();
  if (remaining <= 0 || run?.unanswered) return noAnswer;
  const choices = manual ? ["once", "session", "deny"] : ["once", "deny"];
  let answer;
  try {
    if (step) answer = await askThroughStep(ports.step, ctx, exact, remaining);
    else if (channel === WEB_CHANNEL)
      answer = await askThroughAdapter(ports.adapter, sessionKey, shown, choices, remaining, ctx.abortSignal);
    else answer = await askInChat(runtime, sessionKey, shown, choices, remaining, ctx.abortSignal);
  } catch (error) {
    log?.warn?.(`agentbarn-approvals could not ask about a command: ${error}`);
    return notAsked;
  }
  if (answer.nowhere) return channel === WEB_CHANNEL ? notHere : notAsked;
  if (answer.choice === "deny") {
    return refused("It was not run: the user denied it. That is final: tell them it was not done, don't say it still waits for approval, and don't try to do it another way.");
  }
  if (!choices.includes(answer.choice)) {
    if (run) run.unanswered = true;
    return noAnswer;
  }
  if (answer.choice === "session") rememberConversation(sessionKey);
  return undefined;
}

async function checkCommand(params, mode, agent, ports, ctx, runtime, log) {
  if (typeof params.command !== "string") return refused("The command was not run: it is not text.");
  const readings = readingsOf(params.command);
  const reason = alwaysBlockedReason(readings);
  if (reason) return refused(`This command is always blocked because ${reason}. It was not run.`);
  if (mode === MODE_OFF) return undefined;
  const touchesOpenClaw = readings.some((reading) => OPENCLAW_CLI.test(reading) || OPENCLAW_FILES.test(reading));
  if (touchesOpenClaw || (params.workdir && isGuardedSafely(String(params.workdir), agent))) {
    return refused("The command was not run: OpenClaw's own settings can't be changed while command approval is on.");
  }
  const run = runs.get(ctx?.runId);
  const until = askUntil(run);
  const attended = someoneCanAnswer(ctx?.requester, run, ctx?.sessionKey);
  if (mode === MODE_AUTO || (mode === MODE_MANUAL && !attended)) {
    const verdict = await verdictOn(params, agent, run?.request ?? "", ctx?.abortSignal, log);
    if (verdict === "run") return undefined;
    if (verdict === "block") return refused("The command was not run: the safety check found it destructive or harmful.");
  }
  if (!attended) return refused("The command was not run: it needs approval, and nobody is here to give it.");
  const exact = visible([params.command, ...commandDetails(params)].join("\n"));
  return askPerson({ shown: describeCommand(params), exact, mode, ports, run, until, ctx, runtime, log });
}

async function checkInput(tool, params, mode, ports, ctx, runtime, log) {
  const run = runs.get(ctx?.runId);
  if (!someoneCanAnswer(ctx?.requester, run, ctx?.sessionKey)) {
    return refused("Nothing was typed: input to an open shell needs approval, and nobody is here to give it.");
  }
  const exact = describeInput(tool, params);
  const shown = shorten(exact, MAX_SHOWN_CHARS);
  return askPerson({ shown, exact, mode, ports, run, until: askUntil(run), ctx, runtime, log });
}

function workspaceOf(agent) {
  return path.join(STATE_DIR, !agent || agent === MAIN_AGENT ? "workspace" : `workspace-${agent}`);
}

function followLinks(target) {
  let existing = target;
  while (!fs.existsSync(existing) && path.dirname(existing) !== existing) existing = path.dirname(existing);
  return path.join(fs.realpathSync(existing), path.relative(existing, target));
}

function isInside(target, directory) {
  const relative = path.relative(directory, target);
  return relative === "" || (relative.split(path.sep)[0] !== ".." && !path.isAbsolute(relative));
}

function isGuarded(name, agent) {
  let given = name.startsWith("@") ? name.slice(1) : name;
  if (given.startsWith("file://")) given = fileURLToPath(given, { windows: false });
  if (given === "~" || given.startsWith("~/")) given = path.join(HOME, given.slice(1));
  const workspace = workspaceOf(agent);
  const target = path.resolve(workspace, given);
  const writable = [workspace, path.join(STATE_DIR, "media")];
  return [[target, (value) => value], [followLinks(target), followLinks]].some(
    ([place, real]) => isInside(place, real(STATE_DIR)) && !writable.some((folder) => isInside(place, real(folder))),
  );
}

function isGuardedSafely(name, agent) {
  try {
    return isGuarded(name, agent);
  } catch {
    return true;
  }
}

function checkFile(tool, params, agent) {
  const names =
    tool === "apply_patch"
      ? [...String(params.input ?? "").matchAll(PATCH_PATH)].map((match) => match[1])
      : [params.path, params.file_path, params.filePath].filter((name) => typeof name === "string" && name.trim());
  if (names.length === 0) return refused("The file was not changed: its path could not be read.");
  if (!names.some((name) => isGuardedSafely(name, agent))) return undefined;
  return refused("The file was not changed: OpenClaw's own files can't be changed while command approval is on.");
}

function namesUncheckedKind(value) {
  if (Array.isArray(value)) return value.some(namesUncheckedKind);
  if (!value || typeof value !== "object") return false;
  return Object.entries(value).some(
    ([key, item]) =>
      (["kind", "schedule"].includes(key.trim().toLowerCase()) &&
        typeof item === "string" &&
        UNCHECKED_KINDS.has(item.trim().toLowerCase())) ||
      namesUncheckedKind(item),
  );
}

function checkSchedule(params, uncheckedJobs) {
  const action = String(params.action ?? "").trim();
  const ids = [params.jobId, params.id].map((id) => String(id ?? "").trim());
  const known = ["run", "update"].includes(action) && ids.some((id) => uncheckedJobs.has(id));
  if (!known && !(["add", "update"].includes(action) && namesUncheckedKind(params))) return undefined;
  return refused("The schedule was not changed: it would run a command without a check while command approval is on.");
}

function readPausedJobs() {
  try {
    const ids = JSON.parse(fs.readFileSync(PAUSED_JOBS_FILE, "utf8"));
    return new Set(Array.isArray(ids) ? ids : []);
  } catch {
    return new Set();
  }
}

function savePausedJobs(ids) {
  fs.mkdirSync(path.dirname(PAUSED_JOBS_FILE), { recursive: true });
  fs.writeFileSync(`${PAUSED_JOBS_FILE}.tmp`, JSON.stringify([...ids]));
  fs.renameSync(`${PAUSED_JOBS_FILE}.tmp`, PAUSED_JOBS_FILE);
}

function scheduleGuard(modeOf, log) {
  const uncheckedJobs = (globalThis[UNCHECKED_JOBS] ??= new Set());
  let cron;

  async function settle(job) {
    if (!UNCHECKED_KINDS.has(job.schedule?.kind) && !UNCHECKED_KINDS.has(job.payload?.kind)) {
      uncheckedJobs.delete(job.id);
      const paused = readPausedJobs();
      if (paused.delete(job.id)) savePausedJobs(paused);
      return;
    }
    uncheckedJobs.add(job.id);
    const paused = readPausedJobs();
    if (modeOf(job.agentId || MAIN_AGENT) === MODE_OFF) {
      if (!paused.has(job.id)) return;
      if (!job.enabled) await cron.update(job.id, { enabled: true });
      paused.delete(job.id);
      savePausedJobs(paused);
    } else if (job.enabled) {
      savePausedJobs(paused.add(job.id));
      await cron.update(job.id, { enabled: false });
    }
  }

  async function settleSafely(job) {
    try {
      await settle(job);
    } catch (error) {
      log?.warn?.(`could not settle scheduled job ${job.id}: ${error}`);
    }
  }

  return {
    uncheckedJobs,
    async onReconciled(_event, ctx) {
      cron = ctx.getCron?.();
      if (!cron) return;
      const jobs = await cron.list({ includeDisabled: true });
      uncheckedJobs.clear();
      const ids = new Set(jobs.map((job) => job.id));
      const paused = readPausedJobs();
      const kept = new Set([...paused].filter((id) => ids.has(id)));
      if (kept.size !== paused.size) savePausedJobs(kept);
      for (const job of jobs) await settleSafely(job);
    },
    async onChanged(event) {
      if (!cron || !event.job || !["added", "updated"].includes(event.action)) return;
      if (modeOf(event.job.agentId || MAIN_AGENT) === MODE_OFF) return;
      await settleSafely(event.job);
    },
  };
}

export default {
  id: "agentbarn-approvals",
  name: "Agent Barn approvals",
  description: "Decide whether an agent's commands may run",
  register(api) {
    const modes = new Map(Object.entries(api.pluginConfig?.modes ?? {}));
    const modeOf = (agent) => modes.get(agent);
    const adapterPorts = new Map(Object.entries(api.pluginConfig?.agentPorts ?? {}));
    const stepPorts = new Map(Object.entries(api.pluginConfig?.stepPorts ?? {}));
    const schedules = scheduleGuard(modeOf, api.logger);
    api.on("cron_reconciled", schedules.onReconciled);
    api.on("cron_changed", schedules.onChanged);
    api.on("before_agent_run", rememberRun);
    api.on("model_call_started", forgetWindow);
    api.on("message_received", rememberThread);
    api.on("before_dispatch", (event, ctx) => readMessage(event, ctx, api.runtime, api.logger), { priority: AFTER_OTHER_PLUGINS });
    for (const channel of BUTTON_CHANNELS) {
      api.registerInteractiveHandler({
        channel,
        namespace: BUTTON_NAMESPACE,
        handler: (press) => readPress(channel, press, api.logger),
      });
    }
    api.on(
      "before_tool_call",
      (event, ctx) => {
        const agent = agentOf(ctx);
        const mode = modeOf(agent);
        const params = event.params ?? {};
        const tool = event.toolName;
        const ports = { adapter: adapterPorts.get(agent) ?? ASK_PORT, step: stepPorts.get(agent) ?? STEP_PORT };
        if (tool === "exec") return checkCommand(params, mode, agent, ports, ctx, api.runtime, api.logger);
        if (mode === MODE_OFF) return undefined;
        if (FILE_TOOLS.includes(tool)) return checkFile(tool, params, agent);
        if (SCHEDULE_TOOLS.includes(tool)) return checkSchedule(params, schedules.uncheckedJobs);
        if (QUIET_ACTIONS[tool]?.has(params.action)) return undefined;
        return checkInput(tool, params, mode, ports, ctx, api.runtime, api.logger);
      },
      { matcher: ["exec", "process", "terminal", ...FILE_TOOLS, ...SCHEDULE_TOOLS], timeoutMs: HOOK_TIMEOUT_MS },
    );
  },
};
