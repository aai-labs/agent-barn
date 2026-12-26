import { ArrowUpRight } from "lucide-react";
import { Link, type LinkTarget } from "@/shared/link";

import type { AgentSummary } from "../schemas";
import { canAgent, currentModelOf, formatModelName } from "../utils";
import { useListedAgentHealth } from "../hooks/use-agents-health";
import { AgentAvatar } from "./agent-avatar";
import { AgentMetaBadges } from "./agent-meta-badges";
import { lastActiveOf, presenceOf } from "./agent-presence";

interface AgentCardProps {
  agent: AgentSummary;
  bots: AgentSummary[];
  link: LinkTarget;
}

/** Faces shown behind the parent's avatar: every Bot up to two, else one and a "+N". */
const FAN_FACES = 2;

/** The Parent Agent's Bots fanned out behind its avatar, as a team; decorative, the line below names them. */
function BotFan({ bots }: { bots: AgentSummary[] }) {
  if (bots.length === 0) return null;
  const faces = bots.length <= FAN_FACES ? bots : bots.slice(0, FAN_FACES - 1);
  const rest = bots.length - faces.length;
  const ring = { boxShadow: "0 0 0 2px var(--bg-elev)" };
  return (
    <span aria-hidden="true" data-testid="bot-fan" className="-ml-1.5 flex shrink-0">
      {faces.map((bot, index) => (
        <span
          key={bot.id}
          className="relative -ml-2.5 rounded-full first:ml-0"
          style={{ ...ring, zIndex: FAN_FACES - index }}
        >
          <AgentAvatar agent={bot} size="sm" tone="soft" />
        </span>
      ))}
      {rest > 0 && (
        <span
          className="relative -ml-2.5 grid size-8 place-items-center rounded-full font-mono text-xs font-semibold"
          style={{ ...ring, background: "var(--bg-sunken)", color: "var(--ink-2)" }}
        >
          +{rest}
        </span>
      )}
    </span>
  );
}

function BotLine({ bots }: { bots: AgentSummary[] }) {
  if (bots.length === 0) return null;
  const needingAttention = bots.filter((bot) => bot.status === "ERROR").length;
  const names = bots.map((bot) => bot.name).join(", ");
  return (
    <div className="mt-2.5 flex min-w-0 whitespace-nowrap text-xs" style={{ color: "var(--ink-3)" }}>
      <span className="min-w-0 truncate" title={names}>
        {bots.length} {bots.length === 1 ? "bot" : "bots"} · <span style={{ color: "var(--ink-2)" }}>{names}</span>
      </span>
      {needingAttention > 0 && (
        <span className="shrink-0" style={{ color: "var(--err)" }}>
          &nbsp;· {needingAttention} {needingAttention === 1 ? "needs" : "need"} attention
        </span>
      )}
    </div>
  );
}

export function AgentCard({ agent, bots, link }: AgentCardProps) {
  const hasActivityPermission = canAgent(agent, "activity.read");
  // The Team page reads the whole team's health in one request (`useAgentsHealth`).
  const health = useListedAgentHealth(agent.id, agent.status === "RUNNING" && hasActivityPermission);
  const presence = presenceOf(agent.status, health, hasActivityPermission);
  const creatorName = agent.creator?.fullName?.trim() || agent.creator?.email;
  const createdAt = new Date(agent.createdAt).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
  const lastActive = lastActiveOf(agent);
  const lastActivity = lastActive.at;
  const model = currentModelOf(agent);
  const idle = agent.status === "STOPPED";

  return (
    <Link
      {...link}
      aria-label={`View ${agent.name}`}
      aria-describedby={`${agent.id}-status ${agent.id}-creator ${agent.id}-message`}
      className="group af-card af-card-hover flex min-h-48 flex-col overflow-hidden cursor-pointer no-underline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--accent-color)]"
    >
      <div className="p-4.5 pb-3.5">
        <div className="flex items-center gap-3">
          <span className="flex shrink-0 items-center">
            <span
              className="relative z-10 shrink-0 rounded-full"
              style={bots.length > 0 ? { boxShadow: "0 0 0 2px var(--bg-elev)" } : undefined}
            >
              <AgentAvatar agent={agent} size="md" tone="soft" />
              <span
                aria-hidden="true"
                className={`absolute -right-px -bottom-px size-3 rounded-full border-[2.5px] ${presence.pulse ? "af-dot-pulse" : ""}`}
                style={{ background: presence.dot, borderColor: "var(--bg-elev)", color: presence.dot }}
              />
            </span>
            <BotFan bots={bots} />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex items-start justify-between gap-2">
              <h3
                className="m-0 min-w-0 truncate font-semibold text-base tracking-tight"
                title={agent.name}
                style={{ color: "var(--ink)" }}
              >
                {agent.name}
              </h3>
              {agent.quarantinedAt && (
                <span className="shrink-0">
                  <span
                    className="inline-block rounded-full px-2 py-px text-[0.68rem] font-medium"
                    style={{ background: "var(--err-soft)", color: "var(--err)" }}
                  >
                    Stopped for unusual activity
                  </span>
                </span>
              )}
              {agent.suspendedAt && !agent.quarantinedAt && (
                <span className="shrink-0">
                  <span
                    className="inline-block rounded-full px-2 py-px text-[0.68rem] font-medium"
                    style={{ background: "var(--warn-soft)", color: "var(--warn)" }}
                  >
                    On hold
                  </span>
                </span>
              )}
              {!idle && (
                <span id={`${agent.id}-status`} className="shrink-0">
                  <span
                    className="inline-block rounded-full px-2 py-px text-[0.68rem] font-medium"
                    style={{ background: presence.badge.bg, color: presence.badge.fg }}
                  >
                    {presence.label}
                  </span>
                </span>
              )}
            </div>
            <div
              id={`${agent.id}-creator`}
              className="mt-0.5 flex min-w-0 whitespace-nowrap text-xs"
              style={{ color: "var(--ink-3)" }}
            >
              <span className="min-w-0 truncate" title={creatorName ? `Created by ${creatorName}` : undefined}>
                {creatorName ? (
                  <>
                    By <span style={{ color: "var(--ink-2)" }}>{creatorName}</span>
                  </>
                ) : (
                  "Creator not recorded"
                )}
              </span>
              <span className="shrink-0" title={`Created ${createdAt}`}>
                &nbsp;·&nbsp;<span className="sr-only">Created </span>
                {createdAt}
              </span>
            </div>
          </div>
        </div>

        <AgentMetaBadges agent={agent} className="mt-3.5 flex-wrap" />
        {model && (
          <div
            className="mt-2.5 truncate font-mono text-[0.72rem]"
            title={formatModelName(model)}
            style={{ color: "var(--ink-2)" }}
          >
            {formatModelName(model)}
          </div>
        )}
        <BotLine bots={bots} />
      </div>

      <div
        className="mt-auto flex min-h-16 items-center justify-between gap-3 px-4.5 py-3"
        style={{ background: "var(--bg)", borderTop: "1px solid var(--line)" }}
      >
        {idle ? (
          // A stopped Agent's last activity says nothing new; its state is the news.
          <div id={`${agent.id}-message`}>
            <div className="text-[0.68rem]" style={{ color: "var(--ink-4)" }}>
              Status
            </div>
            <div className="text-[0.95rem] font-semibold tracking-tight" style={{ color: "var(--ink-4)" }}>
              {presence.label}
            </div>
          </div>
        ) : (
          <div id={`${agent.id}-message`} className="min-w-0">
            <div className="text-[0.68rem]" style={{ color: "var(--ink-4)" }}>
              Last active
            </div>
            <div className="flex min-w-0 items-baseline whitespace-nowrap">
              <span
                className="shrink-0 text-[0.95rem] font-semibold tracking-tight"
                style={{ color: lastActive.color }}
              >
                {lastActive.label}
              </span>
              {lastActive.readable && lastActivity && (
                <time
                  dateTime={agent.lastActivityAt!}
                  title={lastActivity.toLocaleString(undefined, {
                    day: "numeric",
                    month: "short",
                    year: "numeric",
                    hour: "2-digit",
                    minute: "2-digit",
                    timeZoneName: "short",
                  })}
                  className="min-w-0 truncate text-xs opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
                  style={{ color: "var(--ink-4)" }}
                >
                  &nbsp;&nbsp;·&nbsp;&nbsp;
                  {lastActivity.toLocaleString(undefined, {
                    day: "numeric",
                    month: "short",
                    year: "numeric",
                    hour: "numeric",
                    minute: "2-digit",
                  })}
                </time>
              )}
            </div>
          </div>
        )}
        <ArrowUpRight
          size={16}
          aria-hidden="true"
          className="shrink-0 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5"
          style={{ color: "var(--ink-3)" }}
        />
      </div>
    </Link>
  );
}
