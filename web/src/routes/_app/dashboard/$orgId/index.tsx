import { createFileRoute } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { useParams } from "@/shared/navigation";
import { Plus } from "lucide-react";
import { z } from "zod";
import { toast } from "sonner";

import { idList, oneOf, text } from "@/shared/search";

import { AppErrorState } from "@/components/app-error-state";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ViewToggle } from "@/components/view-toggle";
import { useCurrentUser } from "@/auth/providers/user-context-provider";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { TierHoldsNotice } from "@/features/tiers/components/tier-holds-notice";
import { useTierEntitlements } from "@/features/tiers/hooks/use-tier-entitlements";
import { allAgentsQuery, useAllAgents } from "@/features/agents/hooks/use-all-agents";
import { warm } from "@/shared/query-client";
import { useAgentsHealth, useListedAgentsHealth } from "@/features/agents/hooks/use-agents-health";
import { AgentCard } from "@/features/agents/components/agent-card";
import { EmptyTeam } from "@/features/agents/components/empty-team";
import { HireDialog, type HireChoice } from "@/features/agents/components/hire-dialog";
import { HireTeammateCard } from "@/features/agents/components/hire-teammate-card";
import { TeamList, TeamListSkeleton } from "@/features/agents/components/team-list";
import {
  filterTeam,
  readsHealth,
  TEAM_STATUS_OPTIONS,
  TEAM_STATUSES,
  TEAM_VIEW_OPTIONS,
  teamFilterOptions,
  type TeamStatusFilter,
} from "@/features/agents/components/team-filters";
import type { AgentSummary } from "@/features/agents/schemas";
import { useTeamViewStore } from "@/features/agents/stores/team-view-store";
import { isQuiet } from "@/features/agents/utils";
import { TaskFilterSelect } from "@/features/tasks/components/task-filter-select";

const TEAM_HEALTH_REFETCH_MS = 30_000;

function LoadingCard() {
  return (
    <div className="af-card flex min-h-48 flex-col overflow-hidden" aria-hidden="true">
      <div className="flex items-center gap-3 p-4.5">
        <Skeleton className="size-11 rounded-full" />
        <div className="flex flex-1 flex-col gap-2">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-3 w-24" />
        </div>
      </div>
      <div className="flex flex-col gap-2 px-4.5 pb-4">
        <Skeleton className="h-3 w-28" />
        <Skeleton className="h-3 w-36" />
      </div>
      <div className="mt-auto px-4.5 py-3" style={{ background: "var(--bg)", borderTop: "1px solid var(--line)" }}>
        <Skeleton className="h-4 w-28" />
      </div>
    </div>
  );
}

function NoMatches({ filtering = false, onClearFilters }: { filtering?: boolean; onClearFilters?: () => void }) {
  return (
    <div
      className="col-span-full flex min-h-56 flex-col items-center justify-center gap-1 text-center"
      style={{ color: "var(--ink-3)" }}
    >
      <div className="font-medium text-[0.9375rem]" style={{ color: "var(--ink)" }}>
        No teammates match
      </div>
      <div className="text-[0.844rem]">
        {filtering ? "Try another name, or clear your search or filters." : "Try another name or clear your search."}
      </div>
      {filtering && onClearFilters && (
        <button type="button" className="af-btn mt-3" onClick={onClearFilters}>
          Clear filters
        </button>
      )}
    </div>
  );
}

function DashboardPage() {
  const params = useParams();
  const orgId = typeof params?.orgId === "string" ? params.orgId : "";
  const [hireOpen, setHireOpen] = useState(false);
  const [hireChoice, setHireChoice] = useState<HireChoice | undefined>();
  const [search, setSearch] = useState("");
  const view = useTeamViewStore((state) => state.view);
  const setView = useTeamViewStore((state) => state.setView);
  // In the URL, as the Task pages keep theirs, so a reload or a shared link keeps them.
  const filters = Route.useSearch();
  const navigate = Route.useNavigate();
  const setFilters = (patch: Partial<typeof filters>) =>
    void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true, resetScroll: false });
  const filtering = !!(filters.status || filters.model || filters.channel);
  const clearFilters = () => setFilters({ status: undefined, model: undefined, channel: undefined });
  const expanded = useMemo(() => new Set(filters.bots ?? []), [filters.bots]);
  const toggleBots = (agentId: string) => {
    const next = new Set(expanded);
    if (!next.delete(agentId)) next.add(agentId);
    setFilters({ bots: next.size > 0 ? [...next] : undefined });
  };
  const { user } = useCurrentUser();
  const { selectedOrganization } = useOrganizationContext();
  const { tier, hasFeature } = useTierEntitlements();
  const premadeOnly = !hasFeature("custom_agents");
  // The none tier allows no agents: the organization subscribes before it hires.
  const needsTier = tier?.activation === "none";
  // The whole team, not its first page: summaries are cheap, and search and filters then
  // cover every teammate. Bots come in the same read and show on their parent's card and row.
  const { agents: agentsWithBots, isLoading, error, refetch } = useAllAgents({ includeBots: true });
  const agents = useMemo(() => agentsWithBots.filter((agent) => !agent.parentAgentId), [agentsWithBots]);
  // One request for the whole team's health, Bots included (they share their parent's pod, so
  // they cost the API no extra probe); each card and row reads its own answer from the cache.
  useAgentsHealth(
    agentsWithBots.filter(readsHealth).map((agent) => agent.id),
    TEAM_HEALTH_REFETCH_MS,
  );
  const health = useListedAgentsHealth(agentsWithBots.map((agent) => ({ id: agent.id, enabled: readsHealth(agent) })));
  const filterOptions = useMemo(() => teamFilterOptions(agentsWithBots), [agentsWithBots]);
  const botsByParent = useMemo(() => {
    const grouped = new Map<string, AgentSummary[]>();
    for (const bot of agentsWithBots) {
      if (!bot.parentAgentId) continue;
      const siblings = grouped.get(bot.parentAgentId) ?? [];
      siblings.push(bot);
      grouped.set(bot.parentAgentId, siblings);
    }
    return grouped;
  }, [agentsWithBots]);

  const hour = new Date().getHours();
  const greet = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const firstName = (user.fullName ?? user.email ?? "").split(" ")[0];
  const running = agents.filter((a) => a.status === "RUNNING").length;
  const idle = agents.filter((a) => a.status === "STOPPED").length;
  const quiet = agents.filter((a) => a.status !== "STOPPED" && isQuiet(a.lastActivityAt)).length;
  const displayedTeam = filterTeam(agents, botsByParent, health, { search, ...filters });
  const hrefOf = (agent: AgentSummary) => `/dashboard/${orgId}/agents/${agent.id}`;

  return (
    <div>
      <div className="mb-8 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1
            className="text-4xl font-medium tracking-[-0.028em] leading-[1.18] m-0 mb-3"
            style={{ color: "var(--ink)" }}
          >
            {greet}, {firstName}
          </h1>
          <div className="text-[0.906rem]" style={{ color: "var(--ink-3)" }}>
            {isLoading
              ? "Loading…"
              : !error && agents.length === 0
                ? "Make room for the work you want to do."
                : `${running} working now · ${idle} idle`}
            {!isLoading && quiet > 0 && <span style={{ color: "var(--warn)" }}> · {quiet} quiet for 2+ weeks</span>}
          </div>
        </div>
      </div>

      {!isLoading && !error && (
        <TierHoldsNotice organizationId={orgId} heldAgents={agents.filter((agent) => agent.suspendedAt).length} />
      )}

      <div className="mb-12">
        <div
          className="mb-5 flex flex-wrap items-center justify-between gap-3 pb-4"
          style={{ borderBottom: "1px solid var(--line)" }}
        >
          <h2 className="text-lg font-semibold tracking-tight m-0" style={{ color: "var(--ink)" }}>
            Your team
          </h2>
          <div className="flex flex-wrap items-center gap-2.5">
            {!isLoading && !error && agents.length > 0 && (
              <ViewToggle views={TEAM_VIEW_OPTIONS} value={view} onChange={setView} />
            )}
            {!isLoading && !error && agents.length > 0 && (
              <Input
                className="w-48"
                type="search"
                aria-label="Search displayed teammates"
                placeholder="Search teammates…"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            )}
            {/* Hiring starts here, with the team; no other page offers it. An empty team
                gets the first-agent welcome instead, so this would only compete with it. */}
            {!isLoading && !error && agents.length > 0 && (
              <button
                type="button"
                className="af-btn af-btn-primary"
                onClick={() => {
                  setHireChoice(undefined);
                  setHireOpen(true);
                }}
              >
                <Plus size={14} aria-hidden /> Hire agent
              </button>
            )}
          </div>
        </div>
        {!isLoading && !error && agents.length > 0 && (
          <div className="mb-4 flex flex-wrap items-end gap-3">
            <TaskFilterSelect
              label="Status"
              allLabel="All statuses"
              value={filters.status}
              options={TEAM_STATUS_OPTIONS}
              onChange={(next) => setFilters({ status: (next ?? undefined) as TeamStatusFilter | undefined })}
            />
            <TaskFilterSelect
              label="Model"
              allLabel="All models"
              value={filters.model}
              options={filterOptions.models}
              onChange={(next) => setFilters({ model: next ?? undefined })}
            />
            <TaskFilterSelect
              label="Channel"
              allLabel="All channels"
              value={filters.channel}
              options={filterOptions.channels}
              onChange={(next) => setFilters({ channel: next ?? undefined })}
            />
          </div>
        )}

        {error ? (
          <AppErrorState
            error={error}
            title="We couldn't load your agents"
            description="The agents list is unavailable right now."
            onRetry={() => {
              void refetch();
            }}
            retryLabel="Retry"
            className="min-h-60 p-0"
          />
        ) : view === "list" && isLoading ? (
          <TeamListSkeleton />
        ) : view === "list" && agents.length > 0 ? (
          displayedTeam.length > 0 ? (
            <TeamList
              entries={displayedTeam}
              health={health}
              expanded={expanded}
              onToggle={toggleBots}
              hrefOf={hrefOf}
            />
          ) : (
            <NoMatches filtering={filtering} onClearFilters={clearFilters} />
          )
        ) : (
          <div
            className="grid gap-4"
            style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 18rem), 1fr))" }}
          >
            {isLoading
              ? Array.from({ length: 3 }).map((_, i) => <LoadingCard key={i} />)
              : displayedTeam.map(({ agent }) => (
                  <AgentCard
                    key={agent.id}
                    agent={agent}
                    bots={botsByParent.get(agent.id) ?? []}
                    href={hrefOf(agent)}
                  />
                ))}
            {!isLoading && agents.length === 0 && needsTier && (
              <EmptyTeam subscribeHref={`/dashboard/${orgId}/billing`} />
            )}
            {!isLoading && agents.length === 0 && !needsTier && (
              <EmptyTeam
                onReady={
                  selectedOrganization?.isTrial || premadeOnly
                    ? () => {
                        setHireChoice("ready");
                        setHireOpen(true);
                      }
                    : undefined
                }
                onCustom={
                  premadeOnly
                    ? undefined
                    : () => {
                        setHireChoice("custom");
                        setHireOpen(true);
                      }
                }
              />
            )}
            {!isLoading && agents.length > 0 && displayedTeam.length === 0 && (
              <NoMatches filtering={filtering} onClearFilters={clearFilters} />
            )}
            {!isLoading && agents.length > 0 && (
              <HireTeammateCard
                onHire={() => {
                  setHireChoice(undefined);
                  setHireOpen(true);
                }}
              />
            )}
          </div>
        )}
      </div>

      {hireOpen && (
        <HireDialog
          initialChoice={hireChoice}
          onClose={() => setHireOpen(false)}
          onHired={({ name }) => {
            setHireOpen(false);
            toast.success(`${name} was hired successfully.`);
          }}
        />
      )}
    </div>
  );
}

export const Route = createFileRoute("/_app/dashboard/$orgId/")({
  // The team's filters, and the list's opened Parent Agents, so a reload or a shared link
  // shows the same teammates and Bots.
  validateSearch: z.object({
    status: oneOf(TEAM_STATUSES),
    model: text,
    channel: text,
    bots: idList,
  }),
  loader: ({ context, params }) =>
    warm(context.queryClient, allAgentsQuery(`/api/v1/organizations/${params.orgId}`, true)),
  component: DashboardPage,
});
