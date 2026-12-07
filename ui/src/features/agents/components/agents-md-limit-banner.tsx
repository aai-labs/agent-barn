"use client";

import Link from "next/link";
import { FileWarning } from "lucide-react";

import type { Agent } from "../schemas";

/**
 * Says that a running Agent's AGENTS.md is longer than its runtime reads whole.
 *
 * OpenClaw keeps only the beginning and end of a longer file and a summary of its middle,
 * with no error anywhere, so rules in the middle of the Template never reach the model.
 * The length is the one the running pod was given; a restart after shortening the
 * Template's AGENTS.md clears it.
 */
export function AgentsMdLimitBanner({
  agent,
  templateHref,
  canEdit,
}: {
  agent: Agent;
  templateHref: string;
  canEdit: boolean;
}) {
  const overLimit = agent.agentsMdOverLimit;
  if (!overLimit) return null;

  return (
    <div
      data-testid="agent-agents-md-limit-banner"
      className="mb-6 flex flex-col gap-3 rounded-2xl px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between"
      style={{
        background: "var(--warn-soft)",
        border: "1px solid color-mix(in srgb, var(--warn) 25%, transparent)",
      }}
    >
      <div className="flex items-start gap-3">
        <span
          className="grid h-8 w-8 flex-shrink-0 place-items-center rounded-lg"
          style={{ background: "color-mix(in srgb, var(--warn) 14%, transparent)", color: "var(--warn)" }}
        >
          <FileWarning size={16} />
        </span>
        <p className="m-0 text-[0.844rem] leading-relaxed" style={{ color: "var(--warn)" }}>
          <span className="font-semibold">Instructions too long.</span> {agent.name}&apos;s AGENTS.md is{" "}
          {overLimit.characters.toLocaleString("en-US")} characters, but its runtime reads only{" "}
          {overLimit.limit.toLocaleString("en-US")}. It keeps the beginning and end and only a summary of the middle,
          so some of the Template&apos;s rules don&apos;t reach the model. Shorten the Template&apos;s AGENTS.md, then
          restart.
        </p>
      </div>
      {canEdit && (
        <Link
          href={templateHref}
          data-testid="agent-agents-md-limit-template-link"
          className="af-btn af-btn-sm flex-shrink-0 self-start sm:self-auto"
        >
          Open Template
        </Link>
      )}
    </div>
  );
}
