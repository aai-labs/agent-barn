import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { oneOfOr } from "@/shared/search";

import { SettingsPageLayout } from "@/components/settings/settings-page-layout";
import { MemoryItemsViewer } from "@/features/agent-memory/components/memory-items-viewer";
import { MemoryAccessPanel } from "@/features/agent-memory/components/memory-access-panel";
import { AgentDefaultsPanel } from "@/features/agent-settings/components/agent-defaults-panel";
import { AgentIdleAutostopPanel } from "@/features/agent-settings/components/agent-idle-autostop-section";
import { ConnectAiAppPanel } from "@/features/connected-apps/components/connect-ai-app-panel";
import { UnusualActivityPanel } from "@/features/anomalies/components/unusual-activity-panel";
import { useAnomalyAvailability } from "@/features/anomalies/hooks/use-anomaly-availability";
import { TemplatesPanel } from "@/features/templates/components/templates-panel";
import { useActiveOrgRole } from "@/features/organizations/hooks/use-active-org-role";
import {
  ORGANIZATION_SETTINGS_SECTION_KEYS,
  visibleOrganizationSettingsSections,
} from "@/features/organizations/components/organization-settings-utils";
import { McpServersPanel } from "@/features/mcp-servers/components/mcp-servers-panel";
import { NetworkAccessPanel } from "@/features/network-access/components/network-access-panel";
import { SharedCredentialsPanel } from "@/features/shared-credentials/components/shared-credentials-panel";
import { SharedTranscriptsPanel } from "@/features/shared-transcripts/components/shared-transcripts-panel";
import { SkillsPanel } from "@/features/skills/components/skills-panel";
import { SpendLimitsPanel } from "@/features/spend-limits/components/spend-limits-panel";
import { SyncProvidersPanel } from "@/features/sync-provider/components/sync-providers-panel";
import { TierHoldsPanel } from "@/features/tiers/components/tier-holds-panel";

function SettingsPage() {
  const { role, canManage, selectedOrganization } = useActiveOrgRole();
  const isMembershipAdmin = role === "OWNER" || role === "ADMIN";
  const activeSection = Route.useSearch({ select: (search) => search.tab });

  const anomalies = useAnomalyAvailability();
  const visibleSections = visibleOrganizationSettingsSections(canManage, isMembershipAdmin, anomalies.settings);
  // A Member who deep-links to an admin-only section lands on the first one they can
  // see rather than an empty page.
  const section = visibleSections.find((item) => item.key === activeSection) ?? visibleSections[0];

  if (!section) return null;

  return (
    <div style={{ background: "var(--bg)" }}>
      <div>
        <SettingsPageLayout
          heading={section.label}
          description={section.description}
          aside={
            <div
              className="rounded-full border px-3 py-1.5 text-[0.78rem]"
              style={{ borderColor: "var(--line)", color: "var(--ink-3)" }}
            >
              {canManage ? "Admin access" : "Read-only access"}
            </div>
          }
        >
          {section.key === "agents" && <AgentDefaultsPanel canEdit={canManage} />}
          {section.key === "spend-limits" && <SpendLimitsPanel />}
          {section.key === "idle-agents" && <AgentIdleAutostopPanel canEdit={canManage} />}
          {section.key === "templates" && <TemplatesPanel scope={{ kind: "organization" }} canManage={canManage} />}
          {section.key === "skills" && <SkillsPanel scope={{ kind: "organization" }} canManage={canManage} />}
          {section.key === "organization-memory" && (
            <MemoryItemsViewer key={selectedOrganization?.id} enabled={isMembershipAdmin} />
          )}
          {section.key === "memory-access" && <MemoryAccessPanel canManage={isMembershipAdmin} />}
          {section.key === "shared-credentials" && <SharedCredentialsPanel />}
          {/* mcp_server.manage belongs to Owner and Admin Memberships only, not platform administrators. */}
          {section.key === "mcp-servers" && <McpServersPanel canManage={isMembershipAdmin} />}
          {section.key === "ai-apps" && selectedOrganization && (
            <ConnectAiAppPanel organizationId={selectedOrganization.id} />
          )}
          {section.key === "unusual-activity" && <UnusualActivityPanel />}
          {section.key === "network-access" && selectedOrganization && (
            <NetworkAccessPanel key={selectedOrganization.id} organizationId={selectedOrganization.id} />
          )}
          {/* shared_transcript.manage belongs to Owner and Admin Memberships; Members see their own shares. */}
          {section.key === "shared-chats" && (
            <SharedTranscriptsPanel scope={{ kind: "organization", canManage: isMembershipAdmin }} />
          )}
          {section.key === "sync" && <SyncProvidersPanel canManage={canManage} />}
          {section.key === "tier" && selectedOrganization && (
            <TierHoldsPanel organizationId={selectedOrganization.id} canManage={isMembershipAdmin} />
          )}
        </SettingsPageLayout>
      </div>
    </div>
  );
}

export const Route = createFileRoute("/_app/dashboard/$orgId/settings/")({
  validateSearch: z.object({ tab: oneOfOr(ORGANIZATION_SETTINGS_SECTION_KEYS, "agents") }),
  search: { middlewares: [stripSearchParams({ tab: "agents" })] },
  component: SettingsPage,
});
