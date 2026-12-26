import { linkOptions, useLocation, useNavigate, useSearch } from "@tanstack/react-router";
import { Fragment, useState } from "react";

import { Link, type LinkTarget } from "@/shared/link";
import { Check, ChevronRight, ChevronsUpDown, Plus } from "lucide-react";

import { ShareIcon } from "@/components/icons";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { AgentAvatar } from "@/features/agents/components/agent-avatar";
import { BotTrustNotice } from "@/features/agents/components/bot-trust-notice";
import { AgentLifecycleMenu } from "@/features/agents/components/agent-lifecycle-menu";
import { AgentUpdateNotice } from "@/features/agents/components/agent-update-banner";
import { ShareDialog } from "@/features/agents/components/share-dialog";
import { NewBotDialog } from "@/features/agents/components/new-bot-dialog";
import { useAgent } from "@/features/agents/hooks/use-agent";
import { useAgentHealth } from "@/features/agents/hooks/use-agent-health";
import { useAgents } from "@/features/agents/hooks/use-agents";
import { useBots } from "@/features/agents/hooks/use-bots";
import { useModels } from "@/features/agents/hooks/use-models";
import { agentStatus } from "@/features/agents/components/status-line";
import type { Agent } from "@/features/agents/schemas";
import { canAgent, currentModelOf, DEFAULT_BOT_LIMIT } from "@/features/agents/utils";
import { useOrganization } from "@/features/organizations/hooks/use-organization";

import { useCachedAgent, useCachedAgentHealth } from "../hooks/use-cached-agent";
import { useContextPanel } from "../hooks/use-context-panel";
import { useIsDesktop } from "../hooks/use-is-desktop";
import { useRailModel } from "../hooks/use-rail-model";
import { parseAgentRoute } from "../nav-model";
import { ContextSwitcher } from "./context-switcher";
import { UserMenu } from "./user-menu";

/**
 * The desktop path bar: where you are, as a path you can switch at each step. The
 * first step is the Organization (or Platform View), the second the Agent when you are
 * inside one (its avatar carries the status dot), and the last the page or section you
 * are on. Inside an Agent a chip with its status, runtime and model follows, beside
 * the update notice, lifecycle and Share actions it bears on; the account menu ends
 * the bar.
 */
export function PathBar() {
  const pathname = useLocation({ select: (location) => location.pathname });
  const panel = useContextPanel();
  const rail = useRailModel();
  const agentRoute = parseAgentRoute(pathname);
  // The bar itself is shown by CSS alone, so it is there on the first desktop paint. Only
  // the Agent's actions wait for the width check: phones show them on the page, and two
  // copies of the lifecycle and Share dialogs must not coexist.
  const isDesktop = useIsDesktop();

  // Where you are, below the Organization (and the Agent): the rail destination, then the
  // selected entries of the panel, deepest last. "Settings / Agents", "Spend / Costs",
  // "Overview / Resource Usage", "Agents / Specs"; inside an Agent "Chat", or
  // "Agent settings / Profile".
  // Every step but the last links to its own page.
  const selected = (panel?.groups ?? [])
    .flatMap((group) => group.items.flatMap((item) => [item, ...(item.children ?? [])]))
    .filter((item) => item.active)
    .map((item) => ({ label: item.label, link: item.link }));
  const railStep = agentRoute ? undefined : rail.items.find((item) => item.active);
  const trail = [
    ...(railStep ? [{ label: railStep.label, link: railStep.link }] : []),
    ...(agentRoute?.rest === "configuration" && panel?.subtitle
      ? [
          {
            label: panel.subtitle,
            link: linkOptions({
              to: "/dashboard/$orgId/agents/$id/configuration",
              params: { orgId: agentRoute.orgId, id: agentRoute.agentId },
            }),
          },
        ]
      : []),
    ...selected,
  ].filter((step, index, steps) => index === 0 || step.label !== steps[index - 1].label);

  return (
    <header
      className="sticky top-0 z-20 hidden h-14 flex-shrink-0 items-center gap-0.5 px-4 lg:flex"
      style={{ background: "var(--bg)", borderBottom: "1px solid var(--line)" }}
    >
      <nav aria-label="Breadcrumb" className="flex min-w-0 flex-1 items-center gap-0.5">
        <ContextSwitcher />
        {agentRoute && (
          <>
            <Separator />
            <AgentSwitcher orgId={agentRoute.orgId} agentId={agentRoute.agentId} rest={agentRoute.rest} />
            <BotSwitcher orgId={agentRoute.orgId} agentId={agentRoute.agentId} rest={agentRoute.rest} />
          </>
        )}
        {trail.map((step, index) => (
          <Fragment key={`${index}-${step.label}`}>
            <Separator />
            {index === trail.length - 1 ? (
              <span className="truncate px-2 text-[14px]" style={{ color: "var(--ink-3)" }} aria-current="page">
                {step.label}
              </span>
            ) : (
              <Link
                {...step.link}
                className="af-hover-bg flex-shrink-0 rounded-md px-2 py-1 text-[14px]"
                style={{ color: "var(--ink-3)" }}
              >
                {step.label}
              </Link>
            )}
          </Fragment>
        ))}
      </nav>
      {agentRoute && isDesktop && <AgentActions orgId={agentRoute.orgId} agentId={agentRoute.agentId} />}
      <div className="ml-2">
        <UserMenu />
      </div>
    </header>
  );
}

function Separator() {
  return (
    <span aria-hidden className="px-0.5 text-[16px] font-light" style={{ color: "var(--ink-5)" }}>
      /
    </span>
  );
}

/**
 * The Agent step of the path: the current Agent, and a list of the team's Agents to
 * move to. Moving keeps the section or settings page you are on, so comparing two
 * Agents' logs is one switch, not a switch and a click.
 */
function AgentSwitcher({ orgId, agentId, rest }: { orgId: string; agentId: string; rest?: string }) {
  const navigate = useNavigate();
  const current = useCachedAgent(orgId, agentId);
  const parentId = current?.parentAgentId ?? agentId;
  const agent = useCachedAgent(orgId, parentId);
  const targetFor = useAgentTarget(orgId, rest);
  // Asked for when the menu first opens, not on every Agent page; the team page's list
  // shares the cache, so coming from it there is nothing to wait for.
  const [opened, setOpened] = useState(false);
  const { agents, isLoading } = useAgents({ enabled: opened });

  return (
    <DropdownMenu modal={false} onOpenChange={(open) => open && setOpened(true)}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={`Switch agent. Current: ${agent?.name ?? "Agent"}`}
          className="af-hover-bg flex min-w-0 items-center gap-2 rounded-lg px-2 py-1.5 text-[14px] font-semibold"
          style={{ color: "var(--ink)" }}
        >
          {agent && <AvatarWithStatus agent={agent} />}
          <span className="max-w-[220px] truncate">{agent?.name ?? "Agent"}</span>
          <ChevronsUpDown size={14} aria-hidden style={{ color: "var(--ink-4)" }} />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="bottom" align="start" sideOffset={6} className="w-64">
        <DropdownMenuLabel>Agents</DropdownMenuLabel>
        {isLoading && agents.length === 0 && (
          <DropdownMenuItem disabled>
            <span className="flex-1" style={{ color: "var(--ink-4)" }}>
              Loading agents…
            </span>
          </DropdownMenuItem>
        )}
        {agents.map((candidate) => (
          <DropdownMenuItem
            key={candidate.id}
            onSelect={() => {
              if (candidate.id !== parentId) void navigate(targetFor(candidate.id));
            }}
          >
            <AgentAvatar agent={candidate} size="xs" />
            <span className="flex-1 truncate">{candidate.name}</span>
            {candidate.id === parentId && <Check aria-label="Current" />}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link to="/dashboard/$orgId" params={{ orgId }}>
            <span className="flex-1">All agents</span>
            <ChevronRight aria-hidden />
          </Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/**
 * Where moving to another Agent lands. The section or settings page you are on carries
 * over, with the time range: they name a place inside the page. A thread or channel is one
 * Agent's and does not. A connection or skill page belongs to the Agent it was opened
 * from, so moving from one lands on the other Agent's own page.
 */
function useAgentTarget(orgId: string, rest?: string) {
  const page = useSearch({ from: "/_app/dashboard/$orgId/agents/$id/", shouldThrow: false });
  const settings = useSearch({ from: "/_app/dashboard/$orgId/agents/$id/configuration", shouldThrow: false });
  return (nextId: string): LinkTarget => {
    const params = { orgId, id: nextId };
    if (rest === "configuration") {
      return linkOptions({
        to: "/dashboard/$orgId/agents/$id/configuration",
        params,
        search: { section: settings?.section },
      });
    }
    return linkOptions({
      to: "/dashboard/$orgId/agents/$id",
      params,
      search: rest ? undefined : { tab: page?.tab, range: page?.range },
    });
  };
}

function BotSwitcher({ orgId, agentId, rest }: { orgId: string; agentId: string; rest?: string }) {
  const navigate = useNavigate();
  const targetFor = useAgentTarget(orgId, rest);
  const current = useCachedAgent(orgId, agentId);
  const parentId = current?.parentAgentId ?? agentId;
  const { agent: parent } = useAgent(parentId);
  const { bots } = useBots(parentId, { enabled: current !== undefined });
  const { organization } = useOrganization(orgId);
  const [adding, setAdding] = useState(false);
  if (!current || !parent) return null;
  const botLimit = organization?.botLimit ?? DEFAULT_BOT_LIMIT;
  const atLimit = bots.length >= botLimit;
  const label = current.parentAgentId ? current.name : "Main";

  return (
    <>
      <Separator />
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label={`Switch bot. Current: ${label}`}
            className="af-hover-bg flex min-w-0 items-center gap-2 rounded-lg px-2 py-1.5 text-[14px] font-semibold"
            style={{ color: "var(--ink)" }}
          >
            {current.parentAgentId && <AvatarWithStatus agent={current} />}
            <span className="max-w-[180px] truncate">{label}</span>
            <ChevronsUpDown size={14} aria-hidden style={{ color: "var(--ink-4)" }} />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent side="bottom" align="start" sideOffset={6} className="w-64">
          <DropdownMenuLabel className="flex items-baseline justify-between">
            Bots
            <span className="text-[12px] font-normal" style={{ color: "var(--ink-4)" }}>
              {bots.length} of {botLimit}
            </span>
          </DropdownMenuLabel>
          {[parent, ...bots].map((candidate) => (
            <DropdownMenuItem
              key={candidate.id}
              onSelect={() => {
                if (candidate.id !== agentId) void navigate(targetFor(candidate.id));
              }}
            >
              <ServedAvatar agent={candidate} />
              <span className="flex-1 truncate">{candidate.name}</span>
              {candidate.id === parent.id && (
                <span className="text-[12px]" style={{ color: "var(--ink-4)" }}>
                  main
                </span>
              )}
              {candidate.id === agentId && <Check aria-label="Current" />}
            </DropdownMenuItem>
          ))}
          {canAgent(parent, "agent.update") && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem disabled={atLimit} onSelect={() => setAdding(true)}>
                <Plus aria-hidden />
                <span className="flex-1">{atLimit ? `New bot (${botLimit} max)` : "New bot"}</span>
              </DropdownMenuItem>
            </>
          )}
          <DropdownMenuSeparator />
          <BotTrustNotice className="px-2 py-1.5" />
        </DropdownMenuContent>
      </DropdownMenu>
      {adding && (
        <NewBotDialog
          parent={parent}
          botCount={bots.length}
          botLimit={botLimit}
          onClose={() => setAdding(false)}
          onAdded={(bot) => {
            setAdding(false);
            void navigate({ to: "/dashboard/$orgId/agents/$id", params: { orgId, id: bot.id } });
          }}
        />
      )}
    </>
  );
}

function AgentActions({ orgId, agentId }: { orgId: string; agentId: string }) {
  const agent = useCachedAgent(orgId, agentId);
  const pod = useCachedAgent(orgId, agent?.parentAgentId ?? agentId);
  if (!agent) return null;
  return <AgentActionButtons agent={agent} pod={pod} />;
}

function AgentActionButtons({ agent, pod }: { agent: Agent; pod: Agent | undefined }) {
  const [shareOpen, setShareOpen] = useState(false);
  const managedPod = canAgent(pod, "agent.lifecycle.manage") ? pod : undefined;
  const canManageAccess = canAgent(agent, "agent.access.manage");
  // A Bot can still offer its parent's update. The combined banner lives on the parent page.
  const combinedBanner = !agent.parentAgentId && agent.restartRequired && !agent.updateInProgress;

  return (
    <div className="flex flex-shrink-0 items-center gap-2">
      <AgentRuntimeChip agent={agent} />
      {managedPod && (
        <div
          className="flex items-center gap-2"
          title={agent.parentAgentId ? `Acts on ${managedPod.name} and every bot in it` : undefined}
        >
          {canAgent(managedPod, "agent.update") && !combinedBanner && <AgentUpdateNotice agent={managedPod} />}
          <AgentLifecycleMenu agent={managedPod} />
        </div>
      )}
      {canManageAccess && (
        <>
          <button type="button" className="af-btn" onClick={() => setShareOpen(true)}>
            <ShareIcon /> Share
          </button>
          <ShareDialog
            agentId={agent.id}
            agentName={agent.name}
            organizationId={agent.organizationId}
            open={shareOpen}
            onOpenChange={setShareOpen}
            parent={agent.parentAgentId ? pod : undefined}
            isBot={agent.parentAgentId !== null}
          />
        </>
      )}
    </div>
  );
}

const RUNTIME_LABELS: Record<Agent["agentType"], string> = {
  hermes: "Hermes",
  openclaw: "OpenClaw",
};

/** How the Agent is doing and what it runs on, read-only and the same on every section. */
function AgentRuntimeChip({ agent }: { agent: Agent }) {
  const { models } = useModels();
  const health = useCachedAgentHealth(agent.id);
  const status = agentStatus(agent.status, health);
  const model = currentModelOf(agent);
  // The Organization's model list names its models; a model outside it shows its id.
  const modelLabel = models.find((option) => option.value === model)?.label ?? model.split("/").at(-1) ?? model;

  return (
    <span
      title={`${status.label} · ${RUNTIME_LABELS[agent.agentType]} runtime, running ${model}`}
      data-testid="agent-runtime-chip"
      className="inline-flex max-w-[340px] items-center gap-1.5 rounded-full px-3 py-1 text-[12.5px]"
      style={{ border: "1px solid var(--line-strong)", color: "var(--ink-3)" }}
    >
      <span className="inline-flex flex-shrink-0 items-center gap-1.5 font-medium" style={{ color: status.textColor }}>
        <span aria-hidden className="h-1.5 w-1.5 rounded-full" style={{ background: status.color }} />
        {status.label}
      </span>
      <span aria-hidden style={{ color: "var(--ink-5)" }}>
        ·
      </span>
      <span className="flex-shrink-0">{RUNTIME_LABELS[agent.agentType]}</span>
      <span aria-hidden style={{ color: "var(--ink-5)" }}>
        ·
      </span>
      <span className="truncate font-semibold" style={{ color: "var(--ink)" }}>
        {modelLabel}
      </span>
    </span>
  );
}

function ServedAvatar({ agent }: { agent: Agent }) {
  useAgentHealth(agent.id, agent.status === "RUNNING" && canAgent(agent, "activity.read"));
  return <AvatarWithStatus agent={agent} />;
}

/** The Agent's avatar with its status as a dot. */
function AvatarWithStatus({ agent }: { agent: Agent }) {
  const health = useCachedAgentHealth(agent.id);
  const dot = agentStatus(agent.status, health);
  return (
    <span className="relative flex-shrink-0" title={dot.label}>
      <AgentAvatar agent={agent} size="xs" />
      <span
        aria-label={dot.label}
        role="img"
        className="absolute -bottom-px -right-px h-2 w-2 rounded-full"
        style={{ background: dot.color, boxShadow: "0 0 0 2px var(--bg)" }}
      />
    </span>
  );
}
