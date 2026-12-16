"use client";

import Link from "next/link";
import { useState } from "react";
import { parseAsBoolean, parseAsStringEnum, useQueryState } from "nuqs";
import { CircleAlert } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { AgentMemorySettings } from "@/features/agent-memory/components/agent-memory-settings";
import { AgentWebhookSettings } from "@/features/agent-webhooks/components/agent-webhook-settings";
import {
  AddAgentMcpServerButton,
  AgentMcpServersSettings,
} from "@/features/mcp-servers/components/agent-mcp-servers-settings";

import { useAgent } from "../hooks/use-agent";
import { useAgentConfiguration } from "../hooks/use-agent-configuration";
import { useAgentHealth } from "../hooks/use-agent-health";
import { usePodAgent } from "../hooks/use-pod-agent";
import { canAgent, podIdOf } from "../utils";
import { AgentAvatar } from "./agent-avatar";
import { AgentChannelSettings } from "./agent-channel-settings";
import { AgentCommandApprovals } from "./agent-command-approvals";
import {
  AGENT_CONFIGURATION_SECTIONS,
  configurationSectionLabel,
  visibleAgentConfigurationSections,
  type AgentConfigurationSectionKey,
} from "./agent-configuration-utils";
import { AgentDangerZoneSettings } from "./agent-danger-zone-settings";
import { AgentErrorBanner } from "./agent-error-banner";
import { AgentStorageMoveNotice } from "./agent-storage-move-notice";
import { AgentKeysSettings } from "./agent-keys-settings";
import { AgentMetaBadges } from "./agent-meta-badges";
import { AgentOverrideSettings } from "./agent-override-settings";
import { AgentProfileSettings } from "./agent-profile-settings";
import { AgentRestorePointsSettings } from "./agent-restore-points-settings";
import { AgentSkillsSettings } from "./agent-skills-settings";
import { AgentSpendLimitSettings } from "./agent-spend-limit-settings";
import { AgentTemplateSelectionSettings } from "./agent-template-selection-settings";

export function AgentConfigurationPage({ agentId }: { agentId: string }) {
  const {
    agent: loadedAgent,
    isLoading: agentLoading,
    error: agentError,
    refetch: refetchAgent,
  } = useAgent(agentId);
  const { agent } = usePodAgent(loadedAgent);
  const {
    configuration,
    isLoading: configurationLoading,
    error: configurationError,
    refetch: refetchConfiguration,
  } = useAgentConfiguration(agentId);
  const canReadActivity = canAgent(agent, "activity.read");
  // Polled while running too: the path bar's status chip reads this health and
  // fetches none of its own, so without it a running Agent reads "Initializing".
  const { health } = useAgentHealth(
    agentId,
    canReadActivity && (agent?.status === "RUNNING" || agent?.status === "ERROR"),
  );
  const canReadCosts = canAgent(agent, "cost.read");
  const sections = visibleAgentConfigurationSections(agent);
  // Parsed against every section, and narrowed to the visible ones below: the visible
  // list depends on the Agent, which has not loaded on first render, and parsing
  // against it then would discard a deep link like ?section=spend.
  const [requestedSection] = useQueryState(
    "section",
    parseAsStringEnum<AgentConfigurationSectionKey>(AGENT_CONFIGURATION_SECTIONS.map((item) => item.key))
      .withDefault("profile")
      .withOptions({ scroll: false, history: "replace" }),
  );
  const activeSection = sections.some((item) => item.key === requestedSection) ? requestedSection : "profile";
  const [connect] = useQueryState("connect", parseAsBoolean.withDefault(false));
  const [editingSection, setEditingSection] = useState<AgentConfigurationSectionKey | null>(null);

  if (agentLoading || configurationLoading) {
    return (
      <div className="animate-pulse">
        <div className="h-8 w-72 rounded-lg" style={{ background: "var(--bg-soft)" }} />
        <div className="mt-6 h-96 rounded-2xl" style={{ background: "var(--bg-soft)" }} />
      </div>
    );
  }

  if (agentError) {
    return (
      <div>
        <AppErrorState
          error={agentError}
          title="We couldn't load this agent"
          onRetry={() => void refetchAgent()}
        />
      </div>
    );
  }

  if (configurationError) {
    return (
      <div>
        <AppErrorState
          error={configurationError}
          title="We couldn't load this configuration"
          onRetry={() => void refetchConfiguration()}
        />
      </div>
    );
  }

  if (!agent || !configuration) return null;

  const homeHref = `/dashboard/${agent.organizationId}`;
  const canEdit = canAgent(agent, "agent.update");
  const canManageSecrets = canAgent(agent, "agent.secret.manage");
  const canDelete = canAgent(agent, "agent.delete");
  const canManageMemory = canAgent(agent, "agent.memory.manage");
  const canManageLifecycle = canAgent(agent, "agent.lifecycle.manage");
  const section = sections.find((item) => item.key === activeSection) ?? sections[0];

  function toggleEditing(sectionKey: AgentConfigurationSectionKey) {
    setEditingSection((current) => (current === sectionKey ? null : sectionKey));
  }

  function handleOverridePublished() {
    setEditingSection(null);
  }

  return (
    <div style={{ background: "var(--bg)" }}>
      <div>

        <div className="mb-8 flex flex-wrap items-start gap-4">
          <AgentAvatar agent={agent} size="lg" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="m-0 text-[2rem] font-semibold tracking-[-0.025em]" style={{ color: "var(--ink)" }}>
                Configuration
              </h1>
              <AgentMetaBadges agent={agent} variant="full" />
            </div>
            <p className="mb-0 mt-1 text-[0.9rem]" style={{ color: "var(--ink-3)" }}>
              {agent.name} · {agent.status === "STOPPED" ? "Stopped" : agent.status === "RUNNING" ? "Running · edits restart the Agent" : "Needs attention"}
            </p>
          </div>
          <div className="rounded-full border px-3 py-1.5 text-[0.78rem]" style={{ borderColor: "var(--line)", color: "var(--ink-3)" }}>
            {canEdit ? "Editor access" : "Read-only access"}
          </div>
        </div>

        {agent.status === "ERROR" &&
          (agent.lastError ? (
            <AgentErrorBanner failure={agent.lastError} className="mb-8">
              {canReadActivity && (
                <Link
                  href={`${homeHref}/agents/${podIdOf(agent)}?tab=logs`}
                  className="mt-2 inline-block font-medium underline underline-offset-3"
                >
                  View Agent logs
                </Link>
              )}
            </AgentErrorBanner>
          ) : (
            <Alert
              variant="destructive"
              className="mb-8 items-start border-destructive/30 bg-destructive/5 px-4 py-3"
            >
              <CircleAlert aria-hidden />
              <AlertTitle>Agent needs attention</AlertTitle>
              <AlertDescription>
                <span className="block">
                  The Agent could not start with its current configuration.
                </span>
                <span className="mt-1 block">
                  {health?.reason ??
                    "Review the Agent logs, resolve the underlying issue, and start the Agent again."}
                </span>
                {canReadActivity && (
                  <Link
                    href={`${homeHref}/agents/${podIdOf(agent)}?tab=logs`}
                    className="mt-1 inline-block font-medium text-destructive underline underline-offset-3"
                  >
                    View Agent logs
                  </Link>
                )}
              </AlertDescription>
            </Alert>
          ))}

        {/* Here too, since the storage it is about is chosen in the Profile section. */}
        {!agent.parentAgentId && <AgentStorageMoveNotice agent={agent} />}

        {/* The navigation panel lists the sections and leads back to the Agent. */}
        <div className="grid gap-8">
          <div className="min-w-0">
            <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h2 className="m-0 text-[1.25rem] font-semibold" style={{ color: "var(--ink)" }}>
                  {configurationSectionLabel(activeSection)}
                </h2>
                <p className="mb-0 mt-1 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
                  {section.description}
                </p>
              </div>
              {activeSection === "mcp" && (
                <AddAgentMcpServerButton agentId={agent.id} canEdit={canEdit && canManageSecrets} />
              )}
            </div>

            {activeSection === "template" && (
              <AgentTemplateSelectionSettings
                agent={agent}
                configuration={configuration}
                canEdit={canEdit}
              />
            )}
            {activeSection === "profile" && (
              <AgentProfileSettings
                agent={agent}
                canEdit={canEdit}
                editing={editingSection === "profile"}
                onEdit={() => toggleEditing("profile")}
              />
            )}
            {activeSection === "channels" && (
              <AgentChannelSettings
                agent={agent}
                agentDescription={configuration.active.description}
                canEdit={canEdit}
                autoOpen={connect}
              />
            )}
            {activeSection === "webhooks" && (
              <AgentWebhookSettings
                agent={agent}
                canEdit={canEdit}
                canManageSecrets={canManageSecrets}
              />
            )}
            {activeSection === "skills" && (
              <AgentSkillsSettings
                agent={agent}
                canEdit={canEdit}
              />
            )}
            {activeSection === "memory" && (
              <AgentMemorySettings
                agent={agent}
                canEdit={canManageMemory}
                editing={editingSection === "memory"}
                onEdit={() => toggleEditing("memory")}
              />
            )}
            {activeSection === "keys" && (
              <>
              <AgentKeysSettings
                agent={agent}
                canEdit={canEdit && canManageSecrets}
                editing={editingSection === "keys"}
                onEdit={() => toggleEditing("keys")}
              />
              </>
            )}
            {activeSection === "mcp" && (
              <AgentMcpServersSettings
                agent={agent}
                canEdit={canEdit && canManageSecrets}
                canRestart={canManageLifecycle}
              />
            )}
            {activeSection === "override" && (
              <AgentOverrideSettings
                agentId={agent.id}
                configuration={configuration}
                canEdit={canEdit}
                editing={editingSection === "override"}
                onEdit={() => toggleEditing("override")}
                onPublished={handleOverridePublished}
              />
            )}
            {activeSection === "spend" && canReadCosts && (
              <AgentSpendLimitSettings
                agentId={agent.id}
                organizationId={agent.organizationId}
                editing={editingSection === "spend"}
                onEdit={() => toggleEditing("spend")}
              />
            )}
            {activeSection === "approvals" && <AgentCommandApprovals agent={agent} />}
            {activeSection === "restore" && canReadActivity && (
              <AgentRestorePointsSettings
                agent={agent}
                active={configuration.active}
                canManage={canManageLifecycle}
                canEditConfiguration={canEdit}
              />
            )}
            {activeSection === "danger" && (
              <AgentDangerZoneSettings agent={agent} canDelete={canDelete} homeHref={homeHref} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
