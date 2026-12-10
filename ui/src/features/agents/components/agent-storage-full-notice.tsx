"use client";

import Link from "next/link";
import { HardDrive } from "lucide-react";

import { formatFileSize, storageUsage } from "@/features/agent-storage-sizes/utils";

import type { Agent } from "../schemas";
import { canAgent } from "../utils";

/**
 * Warns, on every section of the Agent page, that its storage is close to full (from 75%) or
 * nearly full (from 90%), as last measured. Owners and Admins, who can give it more, get a link
 * to its storage; everyone else is told who can.
 */
export function AgentStorageFullNotice({ agent, storageHref }: { agent: Agent; storageHref: string }) {
  const usage = storageUsage(agent);
  if (!usage || usage.level === "ok") return null;
  const critical = usage.level === "critical";
  const tone = critical ? "var(--err)" : "var(--warn)";
  const figures = `${formatFileSize(usage.usedBytes)} of ${formatFileSize(usage.totalBytes)}`;
  const canResize = canAgent(agent, "agent.size.manage");

  return (
    <div
      data-testid="agent-storage-full-notice"
      data-level={usage.level}
      role="status"
      className="mb-6 flex items-center gap-3 rounded-2xl px-4 py-3.5"
      style={{
        background: critical ? "var(--err-soft)" : "var(--warn-soft)",
        border: `1px solid color-mix(in srgb, ${tone} 25%, transparent)`,
      }}
    >
      <span
        className="grid h-8 w-8 flex-shrink-0 place-items-center rounded-lg"
        style={{ background: `color-mix(in srgb, ${tone} 14%, transparent)`, color: tone }}
      >
        <HardDrive size={16} />
      </span>
      <p className="m-0 text-[0.844rem] leading-relaxed" style={{ color: tone }}>
        {critical
          ? `${agent.name} is almost out of storage: it has used ${usage.percent}% (${figures}). `
          : `${agent.name} has used ${usage.percent}% of its storage (${figures}). `}
        Once it&apos;s full, {agent.name} can&apos;t save anything new.{" "}
        {canResize ? (
          <Link href={storageHref} className="font-semibold underline">
            Give it more storage
          </Link>
        ) : (
          "Ask an owner or admin to give it more storage."
        )}
      </p>
    </div>
  );
}
