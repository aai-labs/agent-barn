import { useState } from "react";
import { Building, ChevronDown, Cpu, HardDrive, Loader2, Lock, Play, RotateCcw } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { Badge, type BadgeVariant } from "@/components/badge";
import { ConfirmationDialog } from "@/components/confirmation-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ListPageHeader } from "@/components/list-page-header";
import { OrganizationCombobox } from "@/components/organization-combobox";
import { describeSize } from "@/features/agent-sizes/utils";
import { describeStorageSize, formatStorage } from "@/features/agent-storage-sizes/utils";
import { useLoadMoreOnScroll } from "@/hooks/use-load-more-on-scroll";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";
import { toastError } from "@/shared/toast";

import { usePlatformAgents } from "../hooks/use-platform-agents";
import { useRestartPlatformAgent } from "../hooks/use-restart-platform-agent";
import { useFinishPlatformStorageMove } from "../hooks/use-set-platform-agent-storage-size";
import type { PlatformAgent } from "../schemas";
import { groupByOrganization } from "../utils";
import { OverrideAgentSizeDialog } from "./override-agent-size-dialog";
import { OverrideAgentStorageDialog } from "./override-agent-storage-dialog";
import { Link } from "@/shared/link";

const STATUS_VARIANTS: Record<string, BadgeVariant> = { RUNNING: "ok", ERROR: "danger" };

const RUNTIME_LABELS: Record<string, string> = { OPENCLAW: "OpenClaw", HERMES: "Hermes" };

/**
 * Platform → Agents: every live Agent, grouped by Organization, with the CPU and memory each
 * runs on. A Platform Administrator overrides one Agent's size from here, and restarts any
 * Agent (or starts one that is not running) so a size applies without waiting on its
 * Organization.
 *
 * Platform Oversight Data only: no link into an Organization's Agent pages, which a Platform
 * Administrator without a Membership cannot open.
 */
export function PlatformAgentsPage() {
  const [search, setSearch] = useState("");
  const [organization, setOrganization] = useState<{ id: string; name: string } | null>(null);
  // Each opening gets a fresh dialog, keyed on this count.
  const [overriding, setOverriding] = useState<{ agent: PlatformAgent; opening: number } | null>(null);
  const [overridingStorage, setOverridingStorage] = useState<{ agent: PlatformAgent; opening: number } | null>(null);
  const [restarting, setRestarting] = useState<PlatformAgent | null>(null);
  const restart = useRestartPlatformAgent();
  const { agents, total, hasNextPage, fetchNextPage, isFetchingNextPage, isLoading, error, refetch } =
    usePlatformAgents({ search, organizationId: organization?.id ?? null });
  const loadMoreRef = useLoadMoreOnScroll({
    hasNextPage: Boolean(hasNextPage),
    isFetchingNextPage,
    fetchNextPage: () => void fetchNextPage(),
  });

  const open = (agent: PlatformAgent) => setOverriding((current) => ({ agent, opening: (current?.opening ?? 0) + 1 }));
  const openStorage = (agent: PlatformAgent) =>
    setOverridingStorage((current) => ({ agent, opening: (current?.opening ?? 0) + 1 }));

  return (
    <div data-testid="platform-agents-page">
      <ListPageHeader
        title="Agents"
        description="Every agent on the platform, by organization, with the CPU, memory and storage it has."
        count={total}
        noun="agent"
        onSearch={setSearch}
        searchPlaceholder="Search by agent, bot or organization"
        action={
          <OrganizationCombobox
            organizationId={organization?.id ?? null}
            organizationName={organization?.name ?? null}
            onChange={setOrganization}
          />
        }
      />

      {isLoading ? (
        <p className="m-0 text-[13.5px]" style={{ color: "var(--ink-3)" }}>
          Loading agents…
        </p>
      ) : error ? (
        <AppErrorState
          error={error}
          title="We couldn't load agents"
          description="The platform's agents are unavailable right now."
          onRetry={() => void refetch()}
          retryLabel="Retry"
          className="min-h-[240px] p-0"
        />
      ) : agents.length === 0 ? (
        <div
          className="flex flex-col items-center justify-center rounded-2xl py-16 text-center"
          style={{ border: "1px dashed var(--line-strong)" }}
        >
          <div className="mb-1 text-[15px] font-medium" style={{ color: "var(--ink)" }}>
            No agents found
          </div>
          <div className="text-[13.5px]" style={{ color: "var(--ink-3)" }}>
            Try a different search or organization.
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-5">
          {groupByOrganization(agents).map((group) => (
            <section
              key={group.organizationId}
              className="af-card overflow-x-auto p-0"
              data-testid={`platform-agents-org-${group.organizationId}`}
              aria-label={group.organizationName}
            >
              <div className="flex items-center gap-2 px-4 py-3" style={{ borderBottom: "1px solid var(--line)" }}>
                <Building size={14} style={{ color: "var(--ink-4)", flexShrink: 0 }} />
                <Link
                  to="/dashboard/platform/organizations/$id"
                  params={{ id: group.organizationId }}
                  className="truncate text-[14.5px] font-semibold hover:underline"
                  style={{ color: "var(--ink)" }}
                >
                  {group.organizationName}
                </Link>
                <span className="text-[12.5px]" style={{ color: "var(--ink-4)" }}>
                  {describeCount(group.agents)}
                </span>
              </div>
              {/* Fixed columns, so every Organization's table lines up with the others. */}
              <table className="w-full min-w-[56rem] table-fixed border-collapse text-[0.84rem]">
                <colgroup>
                  <col className="w-[18%]" />
                  <col className="w-[9%]" />
                  <col className="w-[9%]" />
                  <col className="w-[25%]" />
                  <col className="w-[17%]" />
                  <col className="w-[22%]" />
                </colgroup>
                <thead>
                  <tr className="text-left text-[0.75rem]" style={{ color: "var(--ink-4)" }}>
                    <th className="px-4 py-2.5 font-medium">Agent</th>
                    <th className="px-4 py-2.5 font-medium">Runtime</th>
                    <th className="px-4 py-2.5 font-medium">Status</th>
                    <th className="px-4 py-2.5 font-medium">CPU &amp; memory</th>
                    <th className="px-4 py-2.5 font-medium">Storage</th>
                    <th className="px-4 py-2.5" aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {group.agents.map((agent) => (
                    <AgentRow
                      key={agent.id}
                      agent={agent}
                      onOverride={() => open(agent)}
                      onOverrideStorage={() => openStorage(agent)}
                      onRestart={() => {
                        restart.reset();
                        setRestarting(agent);
                      }}
                    />
                  ))}
                </tbody>
              </table>
            </section>
          ))}
          {hasNextPage && (
            <div
              ref={loadMoreRef}
              className="flex items-center justify-center gap-2 py-6 text-[13px]"
              style={{ color: "var(--ink-4)" }}
            >
              <Loader2 width={14} className={isFetchingNextPage ? "animate-spin" : "invisible"} />
              Loading more agents…
            </div>
          )}
        </div>
      )}

      {overridingStorage && (
        <OverrideAgentStorageDialog
          key={overridingStorage.opening}
          agent={overridingStorage.agent}
          open
          onOpenChange={(isOpen) => !isOpen && setOverridingStorage(null)}
        />
      )}

      {overriding && (
        <OverrideAgentSizeDialog
          key={overriding.opening}
          agent={overriding.agent}
          open
          onOpenChange={(isOpen) => !isOpen && setOverriding(null)}
        />
      )}

      {restarting && (
        <ConfirmationDialog
          open
          onOpenChange={(isOpen) => !isOpen && setRestarting(null)}
          title={`${restarting.status === "RUNNING" ? "Restart" : "Start"} ${restarting.name}?`}
          description={
            restarting.status === "RUNNING"
              ? `It stops and starts again on ${restarting.agentSize.name}${withBots(restarting)}. Anything it is doing is interrupted, and ${restarting.organizationName} sees the restart in its activity.`
              : `It starts on ${restarting.agentSize.name}${withBots(restarting)}, and ${restarting.organizationName} sees the start in its activity.`
          }
          confirmLabel={restarting.status === "RUNNING" ? "Restart" : "Start"}
          pendingLabel={restarting.status === "RUNNING" ? "Restarting…" : "Starting…"}
          isPending={restart.isPending}
          onConfirm={async () => {
            try {
              await restart.mutateAsync(restarting.id);
              setRestarting(null);
            } catch {
              /* The error stays in the dialog. */
            }
          }}
        >
          {restart.isError && (
            <p className="m-0 text-[13px]" role="alert" style={{ color: "var(--err)" }}>
              {getErrorDisplay(restart.error).description}
            </p>
          )}
        </ConfirmationDialog>
      )}
    </div>
  );
}

function describeCount(agents: PlatformAgent[]) {
  const bots = agents.reduce((sum, agent) => sum + agent.bots.length, 0);
  const label = `${agents.length} ${agents.length === 1 ? "agent" : "agents"}`;
  return bots > 0 ? `${label} · ${bots} ${bots === 1 ? "bot" : "bots"}` : label;
}

/** Its Bots run in its pod, so they stop and start with it. */
function withBots(agent: PlatformAgent) {
  const count = agent.bots.length;
  return count > 0 ? `, with its ${count === 1 ? "bot" : `${count} bots`}` : "";
}

function AgentRow({
  agent,
  onOverride,
  onOverrideStorage,
  onRestart,
}: {
  agent: PlatformAgent;
  onOverride: () => void;
  onOverrideStorage: () => void;
  onRestart: () => void;
}) {
  const running = agent.status === "RUNNING";
  const finish = useFinishPlatformStorageMove();
  const move = agent.storageMove;
  const moving = Boolean(move?.inProgress || move?.interrupted);
  return (
    <tr data-testid={`platform-agent-row-${agent.id}`} style={{ borderTop: "1px solid var(--line)" }}>
      <td className="px-4 py-3">
        <div className="truncate font-medium" style={{ color: "var(--ink)" }}>
          {agent.name}
        </div>
        {agent.bots.length > 0 && (
          <div
            className="truncate text-[0.75rem]"
            style={{ color: "var(--ink-4)" }}
            data-testid="platform-agent-bots"
            title={agent.bots.map((bot) => `${bot.name} (${bot.status.toLowerCase()})`).join(", ")}
          >
            {agent.bots.length} {agent.bots.length === 1 ? "bot" : "bots"} ·{" "}
            {agent.bots.map((bot) => bot.name).join(", ")}
          </div>
        )}
      </td>
      <td className="px-4 py-3" style={{ color: "var(--ink-3)" }}>
        {RUNTIME_LABELS[agent.agentType] ?? agent.agentType}
      </td>
      <td className="px-4 py-3">
        <Badge variant={STATUS_VARIANTS[agent.status] ?? "neutral"}>{agent.status.toLowerCase()}</Badge>
      </td>
      <td className="px-4 py-3">
        <div className="flex flex-wrap items-center gap-1.5" style={{ color: "var(--ink-2)" }}>
          <span data-testid="platform-agent-size">{describeSize(agent.agentSize)}</span>
          {agent.agentSizeId === null && (
            <span className="text-[0.78rem]" style={{ color: "var(--ink-4)" }}>
              (default)
            </span>
          )}
          {agent.agentSizeSetByPlatform && (
            <Badge variant="accent" title="Set by a platform administrator; the organization can't change it">
              <Lock size={10} /> Set by platform
            </Badge>
          )}
        </div>
        {agent.pendingSize && (
          <div className="mt-0.5 text-[0.72rem]" style={{ color: "var(--ink-4)" }}>
            Pending: applies on restart
          </div>
        )}
      </td>
      <td className="px-4 py-3">
        <StorageCell agent={agent} />
      </td>
      <td className="px-4 py-3">
        <div className="flex justify-end gap-1.5">
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <button type="button" className="af-btn af-btn-sm" aria-label={`Override ${agent.name}`}>
                Override <ChevronDown size={13} />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-44">
              <DropdownMenuItem onSelect={onOverride}>
                <Cpu size={14} /> CPU &amp; memory
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={onOverrideStorage}>
                <HardDrive size={14} /> Storage
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          {move?.interrupted ? (
            <button
              type="button"
              className="af-btn af-btn-sm af-btn-primary"
              disabled={finish.isPending}
              onClick={() => void finish.mutateAsync(agent.id).catch(toastError)}
              aria-label={`Finish moving ${agent.name}'s storage`}
            >
              {finish.isPending ? <Loader2 size={13} className="animate-spin" /> : <HardDrive size={13} />} Finish
              moving
            </button>
          ) : (
            <button
              type="button"
              // Prominent while a size is waiting on it.
              className={`af-btn af-btn-sm${agent.pendingSize ? " af-btn-primary" : ""}`}
              onClick={onRestart}
              disabled={moving}
              aria-label={`${running ? "Restart" : "Start"} ${agent.name}`}
            >
              {running ? <RotateCcw size={13} /> : <Play size={13} />} {running ? "Restart" : "Start"}
            </button>
          )}
        </div>
      </td>
    </tr>
  );
}

/**
 * The storage size an Agent gets, and what it really has when that differs; while its files move
 * to another size, or that move was interrupted, says so instead.
 */
function StorageCell({ agent }: { agent: PlatformAgent }) {
  const size = agent.agentStorageSize;
  const has = agent.provisionedStorageBytes;
  const move = agent.storageMove;
  const moving = Boolean(move?.inProgress || move?.interrupted);
  if (!size) return <span style={{ color: "var(--ink-4)" }}>—</span>;
  return (
    <>
      <div className="flex flex-wrap items-center gap-1.5" style={{ color: "var(--ink-2)" }}>
        <span data-testid="platform-agent-storage">{describeStorageSize(size)}</span>
        {agent.agentStorageSizeId === null && (
          <span className="text-[0.78rem]" style={{ color: "var(--ink-4)" }}>
            (default)
          </span>
        )}
        {agent.agentStorageSizeSetByPlatform && (
          <Badge variant="accent" title="Set by a platform administrator; the organization can't change it">
            <Lock size={10} /> Set by platform
          </Badge>
        )}
      </div>
      {moving ? (
        <div
          className="mt-0.5 text-[0.72rem]"
          data-testid="platform-agent-storage-moving"
          style={{ color: "var(--ink-3)" }}
        >
          {move?.inProgress
            ? `Moving to ${move.targetStorageSize?.name ?? "a new size"}…`
            : `Moving to ${move?.targetStorageSize?.name ?? "a new size"} was interrupted`}
        </div>
      ) : (
        has !== null &&
        has !== size.storageBytes && (
          <div className="mt-0.5 text-[0.72rem]" style={{ color: "var(--ink-4)" }}>
            Has {formatStorage(has)}
          </div>
        )
      )}
    </>
  );
}
