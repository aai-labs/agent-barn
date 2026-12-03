"use client";

import { formatDistanceToNowStrict } from "date-fns";
import { ArrowUpRight } from "lucide-react";
import Link from "next/link";

import type { AgentHealth, AgentSummary } from "../schemas";
import { canAgent, currentModelOf, formatModelName, isQuiet, isRecent } from "../utils";
import { useListedAgentHealth } from "../hooks/use-agents-health";
import { AgentAvatar } from "./agent-avatar";
import { AgentMetaBadges } from "./agent-meta-badges";

interface AgentCardProps {
  agent: AgentSummary;
  bots: AgentSummary[];
  href: string;
}

type Presence = { label: string; dot: string; badge: { bg: string; fg: string }; pulse?: boolean };

// Mirrors StatusLine's states as an avatar dot plus a badge.
function presenceOf(status: AgentSummary["status"], health: AgentHealth | null | undefined, hasActivityPermission: boolean): Presence {
  if (status === "ERROR" || health?.status === "crashed") {
    return { label: "Needs attention", dot: "var(--err)", badge: { bg: "var(--err-soft)", fg: "var(--err)" } };
  }
  if (status === "STOPPED") {
    return { label: "Idle", dot: "var(--ink-4)", badge: { bg: "var(--warn-soft)", fg: "var(--warn)" } };
  }
  if (!hasActivityPermission) {
    return { label: "Running", dot: "var(--ok)", badge: { bg: "var(--bg-soft)", fg: "var(--ink-3)" } };
  }
  if (!health || health.status === "starting" || health.status === "initializing") {
    return { label: "Initializing", dot: "var(--ok)", pulse: true, badge: { bg: "var(--ok-soft)", fg: "var(--ok)" } };
  }
  if (health.status === "ok") {
    return { label: "Working", dot: "var(--ok)", badge: { bg: "color-mix(in srgb, var(--ok) 7%, var(--bg-elev))", fg: "var(--ok)" } };
  }
  return { label: "Disconnected", dot: "var(--warn)", badge: { bg: "var(--warn-soft)", fg: "var(--warn)" } };
}

function BotCount({ bots }: { bots: AgentSummary[] }) {
  if (bots.length === 0) return null;
  const needingAttention = bots.filter((bot) => bot.status === "ERROR").length;
  return (
    <div className="mt-2.5 text-xs" style={{ color: "var(--ink-3)" }}>
      {bots.length} {bots.length === 1 ? "bot" : "bots"}
      {needingAttention > 0 && (
        <span style={{ color: "var(--err)" }}>
          {" "}
          · {needingAttention} {needingAttention === 1 ? "needs" : "need"} attention
        </span>
      )}
    </div>
  );
}

export function AgentCard({ agent, bots, href }: AgentCardProps) {
  const hasActivityPermission = canAgent(agent, "activity.read");
  // The Team page reads the whole team's health in one request (`useAgentsHealth`).
  const health = useListedAgentHealth(agent.id, agent.status === "RUNNING" && hasActivityPermission);
  const presence = presenceOf(agent.status, health, hasActivityPermission);
  const creatorName = agent.creator?.fullName?.trim() || agent.creator?.email;
  const createdAt = new Date(agent.createdAt).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  // Any message or model call, so an Agent working only on schedules or webhooks is not read as dormant.
  const lastActivity = agent.lastActivityAt ? new Date(agent.lastActivityAt) : null;
  const canReadActivity = hasActivityPermission && agent.lastActivityAt !== undefined;
  const model = currentModelOf(agent);
  const idle = agent.status === "STOPPED";

  let recencyColor = "var(--ink-3)";
  if (canReadActivity && (!lastActivity || isQuiet(agent.lastActivityAt))) recencyColor = "var(--warn)";
  else if (isRecent(agent.lastActivityAt)) recencyColor = "var(--ink)";

  return (
    <Link
      href={href}
      aria-label={`View ${agent.name}`}
      aria-describedby={`${agent.id}-status ${agent.id}-creator ${agent.id}-message`}
      className="group af-card af-card-hover flex min-h-48 flex-col overflow-hidden cursor-pointer no-underline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--accent-color)]"
    >
      <div className="p-4.5 pb-3.5">
        <div className="flex items-center gap-3">
          <span className="relative shrink-0">
            <AgentAvatar agent={agent} size="md" tone="soft" />
            <span
              aria-hidden="true"
              className={`absolute -right-px -bottom-px size-3 rounded-full border-[2.5px] ${presence.pulse ? "af-dot-pulse" : ""}`}
              style={{ background: presence.dot, borderColor: "var(--bg-elev)", color: presence.dot }}
            />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex items-start justify-between gap-2">
              <h3 className="m-0 min-w-0 truncate font-semibold text-base tracking-tight" title={agent.name} style={{ color: "var(--ink)" }}>
                {agent.name}
              </h3>
              {agent.quarantinedAt && (
                <span className="shrink-0">
                  <span className="inline-block rounded-full px-2 py-px text-[0.68rem] font-medium" style={{ background: "var(--err-soft)", color: "var(--err)" }}>
                    Stopped for unusual activity
                  </span>
                </span>
              )}
              {agent.suspendedAt && !agent.quarantinedAt && (
                <span className="shrink-0">
                  <span className="inline-block rounded-full px-2 py-px text-[0.68rem] font-medium" style={{ background: "var(--warn-soft)", color: "var(--warn)" }}>
                    On hold
                  </span>
                </span>
              )}
              {!idle && (
                <span id={`${agent.id}-status`} className="shrink-0">
                  <span className="inline-block rounded-full px-2 py-px text-[0.68rem] font-medium" style={{ background: presence.badge.bg, color: presence.badge.fg }}>
                    {presence.label}
                  </span>
                </span>
              )}
            </div>
            <div id={`${agent.id}-creator`} className="mt-0.5 flex min-w-0 whitespace-nowrap text-xs" style={{ color: "var(--ink-3)" }}>
              <span className="min-w-0 truncate" title={creatorName ? `Created by ${creatorName}` : undefined}>
                {creatorName ? <>By <span style={{ color: "var(--ink-2)" }}>{creatorName}</span></> : "Creator not recorded"}
              </span>
              <span className="shrink-0" title={`Created ${createdAt}`}>
                &nbsp;·&nbsp;<span className="sr-only">Created </span>{createdAt}
              </span>
            </div>
          </div>
        </div>

        <AgentMetaBadges agent={agent} className="mt-3.5 flex-wrap" />
        {model && (
          <div className="mt-2.5 truncate font-mono text-[0.72rem]" title={formatModelName(model)} style={{ color: "var(--ink-2)" }}>
            {formatModelName(model)}
          </div>
        )}
        <BotCount bots={bots} />
      </div>

      <div className="mt-auto flex min-h-16 items-center justify-between gap-3 px-4.5 py-3" style={{ background: "var(--bg)", borderTop: "1px solid var(--line)" }}>
        {idle ? (
          // A stopped Agent's last activity says nothing new; its state is the news.
          <div id={`${agent.id}-message`}>
            <div className="text-[0.68rem]" style={{ color: "var(--ink-4)" }}>Status</div>
            <div className="text-[0.95rem] font-semibold tracking-tight" style={{ color: "var(--ink-4)" }}>{presence.label}</div>
          </div>
        ) : (
          <div id={`${agent.id}-message`} className="min-w-0">
            <div className="text-[0.68rem]" style={{ color: "var(--ink-4)" }}>Last active</div>
            <div className="flex min-w-0 items-baseline whitespace-nowrap">
              <span className="shrink-0 text-[0.95rem] font-semibold tracking-tight" style={{ color: recencyColor }}>
                {!canReadActivity ? "Not available" : lastActivity ? formatDistanceToNowStrict(lastActivity, { addSuffix: true }) : "No activity yet"}
              </span>
              {canReadActivity && lastActivity && (
                <time
                  dateTime={agent.lastActivityAt!}
                  title={lastActivity.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" })}
                  className="min-w-0 truncate text-xs opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
                  style={{ color: "var(--ink-4)" }}
                >
                  &nbsp;&nbsp;·&nbsp;&nbsp;{lastActivity.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" })}
                </time>
              )}
            </div>
          </div>
        )}
        <ArrowUpRight size={16} aria-hidden="true" className="shrink-0 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" style={{ color: "var(--ink-3)" }} />
      </div>
    </Link>
  );
}
