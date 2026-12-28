import { useState } from "react";
import { useNavigate } from "@tanstack/react-router";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { useSyncProvidersQuery } from "@/features/sync-provider/hooks/use-sync-providers-query";
import { FILE_SYNC } from "@/features/sync-provider/schemas";
import { toastError } from "@/shared/toast";
import { useDeleteAgent } from "../hooks/use-delete-agent";
import { useSharePointAccess } from "../hooks/use-sharepoint-sign-in";
import type { Agent } from "../schemas";
import { AgentConfigurationSection } from "./agent-configuration-section";
import { organizationLink } from "@/features/organizations/links";

export function AgentDangerZoneSettings({ agent, canDelete }: { agent: Agent; canDelete: boolean }) {
  const navigate = useNavigate();
  const deleteAgent = useDeleteAgent();
  const [retireOpen, setRetireOpen] = useState(false);
  const sharepointAccess = useSharePointAccess(agent.id, {
    enabled: (agent.secrets ?? []).some((secret) => secret.provider === "sharepoint"),
  });
  const sharepointSites = sharepointAccess.data?.mode === "selected_sites" ? sharepointAccess.data.sites : [];
  const { providers } = useSyncProvidersQuery();
  const fileSyncProvider = providers?.find(
    (provider) => provider.connection?.status === "active" && provider.capabilities.includes(FILE_SYNC),
  );

  async function retire() {
    try {
      await deleteAgent.mutateAsync(agent.id);
      void navigate(organizationLink(agent.organizationId));
    } catch (error) {
      toastError(error);
    }
  }

  return (
    <>
      <AgentConfigurationSection
        title="Danger zone"
        description="These actions affect the Agent itself and cannot be undone."
      >
        <div
          className="rounded-xl p-4"
          style={{
            border: "1px solid color-mix(in srgb, var(--err) 35%, var(--line))",
            background: "color-mix(in srgb, var(--err) 5%, transparent)",
          }}
        >
          <div className="font-medium text-[0.9rem]" style={{ color: "var(--err)" }}>
            Retire this Agent
          </div>
          <p className="mb-4 mt-1 text-[0.82rem]" style={{ color: "var(--ink-3)" }}>
            Permanently remove the Agent and its managed runtime resources. This does not restore its configuration
            later.
          </p>
          {canDelete ? (
            <button
              type="button"
              className="af-btn af-btn-sm"
              style={{ borderColor: "var(--err)", color: "var(--err)" }}
              onClick={() => setRetireOpen(true)}
            >
              Retire Agent
            </button>
          ) : (
            <span className="text-[0.8rem]" style={{ color: "var(--ink-4)" }}>
              You need Agent owner permission to retire this Agent.
            </span>
          )}
        </div>
      </AgentConfigurationSection>
      <ConfirmationDialog
        open={retireOpen}
        onOpenChange={setRetireOpen}
        title={`Retire ${agent.name}?`}
        description={
          "This permanently deletes the Agent's managed runtime resources and configuration. This action cannot be undone." +
          (sharepointSites.length > 0
            ? ` Its SharePoint sites (${sharepointSites.join(", ")}) stay granted to its Microsoft Teams app; to take them away, remove all sites under SharePoint in the agent's Integrations first.`
            : "") +
          (fileSyncProvider ? ` Its folder in ${fileSyncProvider.displayName} is deleted too.` : "")
        }
        confirmLabel="Retire Agent"
        pendingLabel="Retiring…"
        onConfirm={() => void retire()}
        isPending={deleteAgent.isPending}
      />
    </>
  );
}
