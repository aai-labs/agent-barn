// Agent Barn: tools every scheduled agent turn keeps, whatever its own toolsAllow names.
// OpenClaw lets a job cap its run to a list of tools (payload.toolsAllow). The list is
// kept and these are added: the Task tool, the shell that runs agentbarn-artifacts,
// agentbarn-memory, aai-cli and gog, file reads (Skills are SKILL.md files), and memory.
// A job without a list, or with "*", already has every tool and is left as it is.
export const AGENT_BARN_COMPULSORY_TOOLS = Object.freeze([
  "agentbarn_task",
  "exec",
  "process",
  "read",
  "memory_search",
  "memory_get",
]);

export function withAgentBarnCompulsoryTools(params) {
  const payload = params?.job?.payload;
  if (!payload || payload.kind !== "agentTurn" || !Array.isArray(payload.toolsAllow)) return params;
  const named = new Set(payload.toolsAllow.map((entry) => (typeof entry === "string" ? entry.trim().toLowerCase() : entry)));
  if (named.has("*")) return params;
  const missing = AGENT_BARN_COMPULSORY_TOOLS.filter((name) => !named.has(name));
  if (missing.length === 0) return params;
  return {
    ...params,
    job: { ...params.job, payload: { ...payload, toolsAllow: [...payload.toolsAllow, ...missing] } },
  };
}
