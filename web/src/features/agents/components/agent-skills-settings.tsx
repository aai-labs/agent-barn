import { useRef, useState } from "react";
import { Link } from "@/shared/navigation";

import { skillDetailHref } from "@/features/skills/scope";

import { useAgentApplyAndRestart } from "../hooks/use-agent-apply-and-restart";
import type { Agent } from "../schemas";
import { AgentConfigurationSection } from "./agent-configuration-section";
import type { AgentConfigurationEditHandle } from "./agent-configuration-utils";
import { AgentSkillsTab } from "./agent-skills-tab";

export function AgentSkillsSettings({ agent, canEdit }: { agent: Agent; canEdit: boolean }) {
  const panelRef = useRef<AgentConfigurationEditHandle>(null);
  const [isDirty, setIsDirty] = useState(false);
  const [isValid, setIsValid] = useState(true);
  const { applyAndRestart, restarts } = useAgentApplyAndRestart(agent);
  const configuredProviders = new Set((agent.secrets ?? []).map((secret) => secret.provider));

  async function applyChanges() {
    const action = panelRef.current;
    if (!action) return;
    await applyAndRestart(action.apply);
  }

  return (
    <AgentConfigurationSection
      title="Skills"
      description="Assigned tools are independent from the Markdown template. Required skills are protected by the active configuration."
      canEdit={canEdit}
      editing={canEdit}
      onApply={applyChanges}
      applyDisabled={!isDirty || !isValid}
      restartOnApply={restarts}
      unstyled={canEdit}
      actionsRenderer={
        canEdit
          ? (actions) => (
              <AgentSkillsTab
                ref={panelRef}
                agent={agent}
                isRunning={false}
                applyActions={actions}
                onDirtyChange={(dirty, valid = true) => {
                  setIsDirty(dirty);
                  setIsValid(valid);
                }}
              />
            )
          : undefined
      }
    >
      {canEdit ? null : agent.skills.length > 0 ? (
        <div className="flex flex-col gap-2">
          {agent.skills.map((skill) => (
            <div
              key={skill.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl px-3.5 py-3"
              style={{ border: "1px solid var(--line)", background: "var(--bg-soft)" }}
            >
              <div>
                <Link
                  href={skillDetailHref({ kind: "agent", agentId: agent.id }, agent.organizationId, skill.id)}
                  className="font-medium text-[0.86rem] hover:underline"
                  style={{ color: "var(--ink-2)" }}
                >
                  {skill.name}
                </Link>
                {skill.requiredProviders.length > 0 && (
                  <span
                    className="ml-2 inline-flex rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold uppercase tracking-wide"
                    style={{
                      color: skill.requiredProviders.every((provider) => configuredProviders.has(provider))
                        ? "var(--ink-3)"
                        : "var(--err)",
                      background: "var(--line)",
                    }}
                  >
                    {skill.requiredProviders.every((provider) => configuredProviders.has(provider))
                      ? "Credentials configured"
                      : "Credentials missing"}
                  </span>
                )}
                <div className="text-[0.76rem]" style={{ color: "var(--ink-4)" }}>
                  {skill.source}
                  {skill.required ? " · Required by active template" : ""}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <span className="font-mono text-[0.72rem]" style={{ color: "var(--ink-4)" }}>
                  v{skill.version}
                </span>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-4)" }}>
          No skills are assigned to this Agent.
        </p>
      )}
    </AgentConfigurationSection>
  );
}
