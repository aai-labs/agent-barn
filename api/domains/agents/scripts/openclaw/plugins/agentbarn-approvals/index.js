const MODE_OFF = "off";
const SESSION_AGENT = /^agent:([^:]+):/;
const HOME = process.env.HOME || "/home/node";

const COMMAND_START =
  "(?:^|[\\n`]|\\$\\()\\s*(?:sudo\\s+(?:-[^\\s]+\\s+)*)?(?:env\\s+(?:\\w+=\\S*\\s+)*)?(?:(?:exec|nohup|setsid|time)\\s+)*\\s*";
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
const SHELL_PAYLOAD = /\b(?:ba|da|z|k)?sh\s+(?:-\S+\s+)*-\w*c\s+(?:'([^']*)'|"((?:[^"\\]|\\.)*)")/gis;

function markCommandStarts(command) {
  let quote = "";
  let marked = "";
  for (let index = 0; index < command.length; index += 1) {
    const char = command[index];
    if (char === "\\" && quote !== "'") {
      marked += char + (command[index + 1] ?? "");
      index += 1;
    } else if (quote) {
      if (char === quote) quote = "";
      marked += char === "\n" ? " " : char;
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

function alwaysBlockedReason(command) {
  const joined = command.replace(/\0/g, "").normalize("NFKC").replace(/\\\r?\n/g, "");
  const payloads = [...joined.matchAll(SHELL_PAYLOAD)].map((match) => match[1] ?? match[2]);
  const readings = [joined, ...payloads].map((text) => unescaped(markCommandStarts(text)));
  return ALWAYS_BLOCKED.find(([pattern]) => readings.some((reading) => pattern.test(reading)))?.[1];
}

function agentOf(ctx) {
  return ctx?.agentId || SESSION_AGENT.exec(ctx?.sessionKey ?? "")?.[1];
}

function refused(blockReason) {
  return { block: true, blockReason };
}

export default {
  id: "agentbarn-approvals",
  name: "Agent Barn approvals",
  description: "Decide whether an agent's commands may run",
  register(api) {
    const modes = new Map(Object.entries(api.pluginConfig?.modes ?? {}));
    api.on(
      "before_tool_call",
      (event, ctx) => {
        const command = event.params?.command;
        if (typeof command !== "string") return refused("The command was not run: it is not text.");
        const reason = alwaysBlockedReason(command);
        if (reason) return refused(`This command is always blocked because ${reason}. It was not run.`);
        if (modes.get(agentOf(ctx)) === MODE_OFF) return undefined;
        return refused("The command was not run: it needs approval, and this Agent can't ask for it yet.");
      },
      { matcher: ["exec"] },
    );
  },
};
