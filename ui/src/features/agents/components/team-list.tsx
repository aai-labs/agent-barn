"use client";

import { ArrowUpRight } from "lucide-react";
import Link from "next/link";

import { Skeleton } from "@/components/ui/skeleton";

import type { AgentHealth, AgentSummary } from "../schemas";
import { canAgent, currentModelOf, formatModelName } from "../utils";
import { AgentAvatar } from "./agent-avatar";
import { AgentMetaBadges } from "./agent-meta-badges";
import { lastActiveOf, presenceOf } from "./agent-presence";

// One template for the header and every row, so the columns line up; below `md` a row stacks.
const COLUMNS = "md:grid md:grid-cols-[minmax(0,2.2fr)_8.5rem_minmax(0,1.4fr)_minmax(0,1fr)_8rem_1rem] md:items-center md:gap-4";

function Pill({ bg, fg, children }: { bg: string; fg: string; children: React.ReactNode }) {
  return (
    <span className="inline-block shrink-0 whitespace-nowrap rounded-full px-2 py-px text-[0.68rem] font-medium" style={{ background: bg, color: fg }}>
      {children}
    </span>
  );
}

function TeamRow({ agent, bots, health, href }: { agent: AgentSummary; bots: AgentSummary[]; health: AgentHealth | null; href: string }) {
  const hasActivityPermission = canAgent(agent, "activity.read");
  const presence = presenceOf(agent.status, health, hasActivityPermission);
  const creatorName = agent.creator?.fullName?.trim() || agent.creator?.email;
  const model = currentModelOf(agent);
  const idle = agent.status === "STOPPED";
  const lastActive = lastActiveOf(agent);
  const botsNeedingAttention = bots.filter((bot) => bot.status === "ERROR").length;

  return (
    <li className="border-b last:border-b-0" style={{ borderColor: "var(--line)" }}>
      <Link
        href={href}
        aria-label={`View ${agent.name}`}
        aria-describedby={idle ? `${agent.id}-row-status` : `${agent.id}-row-status ${agent.id}-row-activity`}
        className={`group flex flex-col gap-2 px-4.5 py-3 no-underline hover:bg-[var(--bg-soft)] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[var(--accent-color)] ${COLUMNS}`}
      >
        <div className="flex min-w-0 items-center gap-3">
          <AgentAvatar agent={agent} size="sm" tone="soft" />
          <div className="min-w-0">
            <div className="flex min-w-0 items-center gap-2">
              <span className="min-w-0 truncate font-semibold text-[0.9rem] tracking-tight" title={agent.name} style={{ color: "var(--ink)" }}>
                {agent.name}
              </span>
              {agent.quarantinedAt && <Pill bg="var(--err-soft)" fg="var(--err)">Stopped for unusual activity</Pill>}
              {agent.suspendedAt && !agent.quarantinedAt && <Pill bg="var(--warn-soft)" fg="var(--warn)">On hold</Pill>}
            </div>
            <div className="truncate text-xs" style={{ color: "var(--ink-3)" }}>
              {creatorName ? <>By <span style={{ color: "var(--ink-2)" }}>{creatorName}</span></> : "Creator not recorded"}
              {bots.length > 0 && (
                <>
                  {" "}· {bots.length} {bots.length === 1 ? "bot" : "bots"}
                  {botsNeedingAttention > 0 && <span style={{ color: "var(--err)" }}> · {botsNeedingAttention} {botsNeedingAttention === 1 ? "needs" : "need"} attention</span>}
                </>
              )}
            </div>
          </div>
        </div>
        <div id={`${agent.id}-row-status`}>
          <Pill bg={presence.badge.bg} fg={presence.badge.fg}>{presence.label}</Pill>
        </div>
        <div className="min-w-0 truncate font-mono text-[0.72rem]" title={model ? formatModelName(model) : undefined} style={{ color: model ? "var(--ink-2)" : "var(--ink-4)" }}>
          <span className="sr-only">Model </span>
          {model ? formatModelName(model) : "No model"}
        </div>
        <AgentMetaBadges agent={agent} className="flex-wrap" />
        {/* A stopped Agent's last activity says nothing new; its status pill is the news. */}
        <div id={`${agent.id}-row-activity`} className={`text-[0.8rem] whitespace-nowrap ${idle ? "hidden md:block" : ""}`} style={{ color: idle ? "var(--ink-4)" : lastActive.color }}>
          <span className="md:sr-only">Last active </span>
          {idle ? <span aria-hidden="true">—</span> : lastActive.label}
        </div>
        <ArrowUpRight size={14} aria-hidden="true" className="hidden shrink-0 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 md:block" style={{ color: "var(--ink-3)" }} />
      </Link>
    </li>
  );
}

/** The list's shape while the team loads, so a list view does not first show cards. */
export function TeamListSkeleton() {
  return (
    <div className="af-card overflow-hidden" style={{ padding: 0 }} aria-hidden="true" data-testid="team-list-skeleton">
      {Array.from({ length: 3 }).map((_, index) => (
        <div key={index} className={`flex flex-col gap-2 border-b px-4.5 py-3 last:border-b-0 ${COLUMNS}`} style={{ borderColor: "var(--line)" }}>
          <div className="flex items-center gap-3">
            <Skeleton className="size-8 rounded-full" />
            <div className="flex flex-col gap-1.5">
              <Skeleton className="h-3.5 w-28" />
              <Skeleton className="h-3 w-20" />
            </div>
          </div>
          <Skeleton className="h-4 w-16 rounded-full" />
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-4 w-20" />
          <Skeleton className="h-3 w-16" />
          <span />
        </div>
      ))}
    </div>
  );
}

/** The Team page's list view: one row per teammate, with what its card shows in columns. */
export function TeamList({
  agents,
  health,
  botsByParent,
  hrefOf,
}: {
  agents: AgentSummary[];
  health: Map<string, AgentHealth | null>;
  botsByParent: Map<string, AgentSummary[]>;
  hrefOf: (agent: AgentSummary) => string;
}) {
  return (
    <div className="af-card overflow-hidden" style={{ padding: 0 }}>
      <div
        aria-hidden="true"
        className={`hidden px-4.5 py-2.5 text-[0.72rem] font-medium ${COLUMNS}`}
        style={{ color: "var(--ink-4)", borderBottom: "1px solid var(--line)", background: "var(--bg)" }}
      >
        <span>Teammate</span>
        <span>Status</span>
        <span>Model</span>
        <span>Runtime &amp; channels</span>
        <span>Last active</span>
        <span />
      </div>
      <ul aria-label="Teammates" className="m-0 list-none p-0">
        {agents.map((agent) => (
          <TeamRow key={agent.id} agent={agent} bots={botsByParent.get(agent.id) ?? []} health={health.get(agent.id) ?? null} href={hrefOf(agent)} />
        ))}
      </ul>
    </div>
  );
}
