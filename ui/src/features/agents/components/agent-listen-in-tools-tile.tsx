"use client";

import { RotateCcw } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { toastError } from "@/shared/toast";

import { useRestartAgent } from "../hooks/use-restart-agent";
import { useSetAgentListenInTools } from "../hooks/use-set-agent-listen-in-tools";
import type { Agent } from "../schemas";
import { canAgent, volumeHeld } from "../utils";

/** The tools "Post and web search only" allows on each runtime, besides posting. */
const SEARCH_ONLY: Record<Agent["agentType"], string[]> = {
  openclaw: ["web_search", "web_fetch", "x_search"],
  hermes: ["web_search", "web_extract"],
};
const TOOL_NAME = /^[A-Za-z0-9_.:-]{1,64}$/;
const MAX_TOOLS = 50;

type Mode = "all" | "search" | "custom";

function modeOf(agent: Agent): Mode {
  const tools = agent.listenInAllowedTools;
  if (tools === null) return "all";
  const preset = SEARCH_ONLY[agent.agentType];
  const same =
    tools.length === preset.length &&
    preset.every((tool) => tools.includes(tool));
  return same ? "search" : "custom";
}

function parseTools(text: string): { tools: string[]; error: string | null } {
  const tools = [
    ...new Set(
      text
        .split(/[\s,]+/)
        .map((tool) => tool.trim())
        .filter(Boolean),
    ),
  ];
  const bad = tools.find((tool) => !TOOL_NAME.test(tool));
  if (bad) {
    return {
      tools,
      error: `"${bad}" is not a tool name: use letters, digits and _ . : - only, up to 64 characters.`,
    };
  }
  if (tools.length > MAX_TOOLS) {
    return { tools, error: `List at most ${MAX_TOOLS} tools.` };
  }
  return { tools, error: null };
}

function summary(agent: Agent, mode: Mode): string {
  if (mode === "all") return "All tools";
  if (mode === "search") return "Post and web search only";
  const count = agent.listenInAllowedTools?.length ?? 0;
  return count === 0
    ? "Post only"
    : `Post and ${count} listed tool${count === 1 ? "" : "s"}`;
}

/**
 * The tools an Agent may use on listen-in turns, in its Messaging connections, beside the
 * Connections whose Listen-in channels it governs. Shown only while one of them has any.
 *
 * A listen-in turn answers a message that doesn't mention the Agent, in a channel its
 * Connection listens in. By default it may use every tool, to check facts before it speaks,
 * and is told never to change anything there. Owners and Admins can limit it to web search or
 * to listed tools; posting always works. Saved at once, applied at the next start.
 */
export function AgentListenInToolsTile({ agent }: { agent: Agent }) {
  const setTools = useSetAgentListenInTools();
  const restartAgent = useRestartAgent();
  const canRestart = canAgent(agent, "agent.lifecycle.manage");
  const canManage = canAgent(agent, "agent.listen_in.manage");
  const mode = modeOf(agent);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const parsed = parseTools(draft);
  const postingTool = agent.agentType === "hermes" ? "post_to_room" : "message";

  const save = (allowedTools: string[] | null) =>
    setTools.mutate(
      { agentId: agent.id, allowedTools },
      {
        onSuccess: (updated) => {
          setEditing(false);
          toast.success(
            updated.pendingListenInTools
              ? `${updated.name}'s listen-in tools change when it restarts`
              : `Listen-in tools saved for ${updated.name}`,
          );
        },
        onError: (error) => toastError(error),
      },
    );

  const choose = (next: Mode) => {
    if (next === "custom") {
      setDraft((agent.listenInAllowedTools ?? []).join("\n"));
      setEditing(true);
      return;
    }
    setEditing(false);
    if (next !== mode)
      save(next === "all" ? null : SEARCH_ONLY[agent.agentType]);
  };

  const selected: Mode = editing ? "custom" : mode;

  return (
    <div
      className="rounded-xl px-3.5 py-3"
      data-testid="agent-listen-in-tools-tile"
      style={{ border: "1px solid var(--line)", background: "var(--bg-soft)" }}
    >
      <div
        className="text-[0.72rem] font-semibold uppercase tracking-[0.08em]"
        style={{ color: "var(--ink-4)" }}
      >
        Listen-in tools
      </div>
      {canManage ? (
        <select
          className="af-select mt-1 w-full"
          aria-label="Listen-in tools"
          data-testid="agent-listen-in-tools-select"
          disabled={setTools.isPending}
          value={selected}
          onChange={(event) => choose(event.target.value as Mode)}
        >
          <option value="all">All tools</option>
          <option value="search">Post and web search only</option>
          <option value="custom">Only listed tools…</option>
        </select>
      ) : (
        <div
          className="mt-1 text-[0.9rem]"
          data-testid="agent-listen-in-tools-summary"
          style={{ color: "var(--ink-2)" }}
        >
          {summary(agent, mode)}
        </div>
      )}
      <p className="mb-0 mt-1 text-[0.72rem]" style={{ color: "var(--ink-4)" }}>
        What the agent may use on messages that don&apos;t mention it in
        listen-in channels. It is told to check facts but never change anything
        there. Posting always works.
      </p>
      {mode === "custom" && !editing && agent.listenInAllowedTools && (
        <p
          className="mb-0 mt-1 break-words text-[0.72rem]"
          data-testid="agent-listen-in-tools-list"
          style={{ color: "var(--ink-3)" }}
        >
          {[postingTool, ...agent.listenInAllowedTools].join(", ")}
        </p>
      )}
      {canManage && editing && (
        <div className="mt-2">
          <textarea
            className="af-input w-full font-mono text-[0.78rem]"
            rows={3}
            aria-label="Allowed listen-in tools"
            data-testid="agent-listen-in-tools-input"
            placeholder={SEARCH_ONLY[agent.agentType].join("\n")}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
          {parsed.error && (
            <p
              className="mb-0 mt-1 text-[0.72rem]"
              data-testid="agent-listen-in-tools-error"
              style={{ color: "var(--warn)" }}
            >
              {parsed.error}
            </p>
          )}
          <div className="mt-1.5 flex flex-wrap gap-2">
            <button
              type="button"
              className="af-btn af-btn-sm"
              data-testid="agent-listen-in-tools-save"
              disabled={setTools.isPending || parsed.error !== null}
              onClick={() => save(parsed.tools)}
            >
              {setTools.isPending ? "Saving…" : "Save"}
            </button>
            <button
              type="button"
              className="af-btn af-btn-sm"
              onClick={() => setEditing(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}
      {agent.pendingListenInTools && (
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          <span
            className="text-[0.72rem]"
            data-testid="agent-pending-listen-in-tools-note"
            style={{ color: "var(--ink-4)" }}
          >
            Pending: applies on restart
          </span>
          {canRestart && (
            <button
              type="button"
              className="af-btn af-btn-sm"
              data-testid="agent-pending-listen-in-tools-restart"
              disabled={restartAgent.isPending || volumeHeld(agent)}
              onClick={() =>
                void restartAgent.restart(agent.id).catch(toastError)
              }
            >
              <RotateCcw size={13} />{" "}
              {restartAgent.isPending ? "Restarting…" : "Restart to apply"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
