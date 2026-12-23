import { ArrowUpRight, ChevronRight } from "lucide-react";
import { Link, type LinkTarget } from "@/shared/link";

import { Skeleton } from "@/components/ui/skeleton";

import type { AgentHealth, AgentSummary } from "../schemas";
import { canAgent, currentModelOf, formatModelName } from "../utils";
import { AgentAvatar } from "./agent-avatar";
import { AgentMetaBadges } from "./agent-meta-badges";
import { lastActiveOf, presenceOf } from "./agent-presence";
import type { TeamEntry } from "./team-filters";

// One template for the header and every row, so the columns line up; below `md` a row stacks.
const COLUMNS =
  "md:grid md:grid-cols-[minmax(0,2.2fr)_8.5rem_minmax(0,1.4fr)_minmax(0,1fr)_8rem_1rem] md:items-center md:gap-4";
// The column left of every row that holds a Parent Agent's expand button, so names line up.
const TOGGLE_COLUMN = "flex w-10 shrink-0 justify-end pt-3.5 md:items-center md:pt-0";

function Pill({ bg, fg, children }: { bg: string; fg: string; children: React.ReactNode }) {
  return (
    <span
      className="inline-block shrink-0 whitespace-nowrap rounded-full px-2 py-px text-[0.68rem] font-medium"
      style={{ background: bg, color: fg }}
    >
      {children}
    </span>
  );
}

/** The columns every row shares after the teammate cell: status, model, runtime and channels, last activity. */
function RowColumns({
  agent,
  health,
  idPrefix,
}: {
  agent: AgentSummary;
  health: AgentHealth | null;
  idPrefix: string;
}) {
  const presence = presenceOf(agent.status, health, canAgent(agent, "activity.read"));
  const model = currentModelOf(agent);
  const idle = agent.status === "STOPPED";
  const lastActive = lastActiveOf(agent);
  return (
    <>
      <div id={`${idPrefix}-status`}>
        <Pill bg={presence.badge.bg} fg={presence.badge.fg}>
          {presence.label}
        </Pill>
      </div>
      <div
        className="min-w-0 truncate font-mono text-[0.72rem]"
        title={model ? formatModelName(model) : undefined}
        style={{ color: model ? "var(--ink-2)" : "var(--ink-4)" }}
      >
        <span className="sr-only">Model </span>
        {model ? formatModelName(model) : "No model"}
      </div>
      <AgentMetaBadges agent={agent} className="flex-wrap" />
      {/* A stopped Agent's last activity says nothing new; its status pill is the news. */}
      <div
        id={`${idPrefix}-activity`}
        className={`text-[0.8rem] whitespace-nowrap ${idle ? "hidden md:block" : ""}`}
        style={{ color: idle ? "var(--ink-4)" : lastActive.color }}
      >
        <span className="md:sr-only">Last active </span>
        {idle ? <span aria-hidden="true">—</span> : lastActive.label}
      </div>
      <ArrowUpRight
        size={14}
        aria-hidden="true"
        className="hidden shrink-0 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 md:block"
        style={{ color: "var(--ink-3)" }}
      />
    </>
  );
}

const ROW_LINK = `group flex min-w-0 flex-1 flex-col gap-2 py-3 pr-4.5 pl-2 no-underline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[var(--accent-color)] ${COLUMNS}`;

function BotRow({ bot, health, link }: { bot: AgentSummary; health: AgentHealth | null; link: LinkTarget }) {
  const idPrefix = `${bot.id}-row`;
  return (
    <li
      className="flex border-t hover:bg-[var(--bg-soft)]"
      style={{ borderColor: "var(--line)", background: "color-mix(in srgb, var(--bg-soft) 45%, transparent)" }}
    >
      <span aria-hidden="true" className={TOGGLE_COLUMN} />
      <Link
        {...link}
        aria-label={`View ${bot.name}`}
        aria-describedby={bot.status === "STOPPED" ? `${idPrefix}-status` : `${idPrefix}-status ${idPrefix}-activity`}
        className={ROW_LINK}
      >
        <div className="flex min-w-0 items-center gap-2.5 pl-5">
          <AgentAvatar agent={bot} size="xs" tone="soft" />
          <span
            className="min-w-0 truncate text-[0.85rem] font-medium tracking-tight"
            title={bot.name}
            style={{ color: "var(--ink)" }}
          >
            {bot.name}
          </span>
          <span
            className="shrink-0 rounded border px-1 text-[0.62rem] font-medium"
            style={{ borderColor: "var(--line)", color: "var(--ink-3)" }}
          >
            Bot
          </span>
          {bot.suspendedAt && !bot.quarantinedAt && (
            <Pill bg="var(--warn-soft)" fg="var(--warn)">
              On hold
            </Pill>
          )}
        </div>
        <RowColumns agent={bot} health={health} idPrefix={idPrefix} />
      </Link>
    </li>
  );
}

function TeamRow({
  entry,
  health,
  linkOf,
  open,
  onToggle,
}: {
  entry: TeamEntry;
  health: Map<string, AgentHealth | null>;
  linkOf: (agent: AgentSummary) => LinkTarget;
  open: boolean;
  onToggle: () => void;
}) {
  const { agent, bots, botMatched } = entry;
  const creatorName = agent.creator?.fullName?.trim() || agent.creator?.email;
  const idPrefix = `${agent.id}-row`;
  const botsId = `${agent.id}-bots`;
  const botsNeedingAttention = bots.filter((bot) => bot.status === "ERROR").length;

  return (
    <li className="border-b last:border-b-0" style={{ borderColor: "var(--line)" }}>
      <div className="flex hover:bg-[var(--bg-soft)]">
        <div className={TOGGLE_COLUMN}>
          {bots.length > 0 && (
            <button
              type="button"
              aria-expanded={open}
              aria-controls={open ? botsId : undefined}
              // A search or filter that matched a Bot keeps its parent open, so the match stays in sight.
              disabled={botMatched}
              title={botMatched ? "Open because a bot matches your search or filters" : undefined}
              aria-label={`${open ? "Hide" : "Show"} ${agent.name}'s bots`}
              onClick={onToggle}
              className="grid size-6 place-items-center rounded-md hover:bg-[var(--bg-sunken)] focus-visible:outline-2 focus-visible:outline-[var(--accent-color)] disabled:cursor-default disabled:opacity-50 disabled:hover:bg-transparent"
              style={{ color: "var(--ink-3)" }}
            >
              <ChevronRight
                size={14}
                aria-hidden="true"
                className={`transition-transform ${open ? "rotate-90" : ""}`}
              />
            </button>
          )}
        </div>
        <Link
          {...linkOf(agent)}
          aria-label={`View ${agent.name}`}
          aria-describedby={
            agent.status === "STOPPED" ? `${idPrefix}-status` : `${idPrefix}-status ${idPrefix}-activity`
          }
          className={ROW_LINK}
        >
          <div className="flex min-w-0 items-center gap-3">
            <AgentAvatar agent={agent} size="sm" tone="soft" />
            <div className="min-w-0">
              <div className="flex min-w-0 items-center gap-2">
                <span
                  className="min-w-0 truncate font-semibold text-[0.9rem] tracking-tight"
                  title={agent.name}
                  style={{ color: "var(--ink)" }}
                >
                  {agent.name}
                </span>
                {agent.quarantinedAt && (
                  <Pill bg="var(--err-soft)" fg="var(--err)">
                    Stopped for unusual activity
                  </Pill>
                )}
                {agent.suspendedAt && !agent.quarantinedAt && (
                  <Pill bg="var(--warn-soft)" fg="var(--warn)">
                    On hold
                  </Pill>
                )}
              </div>
              <div className="truncate text-xs" style={{ color: "var(--ink-3)" }}>
                {creatorName ? (
                  <>
                    By <span style={{ color: "var(--ink-2)" }}>{creatorName}</span>
                  </>
                ) : (
                  "Creator not recorded"
                )}
                {bots.length > 0 && (
                  <>
                    {" "}
                    · {bots.length} {botMatched ? "matching " : ""}
                    {bots.length === 1 ? "bot" : "bots"}
                    {botsNeedingAttention > 0 && (
                      <span style={{ color: "var(--err)" }}>
                        {" "}
                        · {botsNeedingAttention} {botsNeedingAttention === 1 ? "needs" : "need"} attention
                      </span>
                    )}
                  </>
                )}
              </div>
            </div>
          </div>
          <RowColumns agent={agent} health={health.get(agent.id) ?? null} idPrefix={idPrefix} />
        </Link>
      </div>
      {open && (
        <ul id={botsId} aria-label={`${agent.name}'s bots`} className="m-0 list-none p-0">
          {bots.map((bot) => (
            <BotRow key={bot.id} bot={bot} health={health.get(bot.id) ?? null} link={linkOf(bot)} />
          ))}
        </ul>
      )}
    </li>
  );
}

/** The list's shape while the team loads, so a list view does not first show cards. */
export function TeamListSkeleton() {
  return (
    <div className="af-card overflow-hidden" style={{ padding: 0 }} aria-hidden="true" data-testid="team-list-skeleton">
      {Array.from({ length: 3 }).map((_, index) => (
        <div key={index} className="flex border-b last:border-b-0" style={{ borderColor: "var(--line)" }}>
          <span className={TOGGLE_COLUMN} />
          <div className={`flex flex-1 flex-col gap-2 py-3 pr-4.5 pl-2 ${COLUMNS}`}>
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
        </div>
      ))}
    </div>
  );
}

/**
 * The Team page's list view: one row per Parent Agent, with what its card shows in columns,
 * and its Bots as rows of their own under it when opened.
 */
export function TeamList({
  entries,
  health,
  expanded,
  onToggle,
  linkOf,
}: {
  entries: TeamEntry[];
  health: Map<string, AgentHealth | null>;
  /** The Parent Agents the viewer opened. */
  expanded: ReadonlySet<string>;
  onToggle: (agentId: string) => void;
  linkOf: (agent: AgentSummary) => LinkTarget;
}) {
  return (
    <div className="af-card overflow-hidden" style={{ padding: 0 }}>
      <div
        aria-hidden="true"
        className="hidden md:flex"
        style={{ borderBottom: "1px solid var(--line)", background: "var(--bg)" }}
      >
        <span className={TOGGLE_COLUMN} />
        <div
          className={`flex-1 py-2.5 pr-4.5 pl-2 text-[0.72rem] font-medium ${COLUMNS}`}
          style={{ color: "var(--ink-4)" }}
        >
          <span>Teammate</span>
          <span>Status</span>
          <span>Model</span>
          <span>Runtime &amp; channels</span>
          <span>Last active</span>
          <span />
        </div>
      </div>
      <ul aria-label="Teammates" className="m-0 list-none p-0">
        {entries.map((entry) => (
          <TeamRow
            key={entry.agent.id}
            entry={entry}
            health={health}
            linkOf={linkOf}
            open={entry.bots.length > 0 && (entry.botMatched || expanded.has(entry.agent.id))}
            onToggle={() => onToggle(entry.agent.id)}
          />
        ))}
      </ul>
    </div>
  );
}
