import { getRouteApi } from "@tanstack/react-router";
import { ExternalLink, Plug } from "lucide-react";

import { useCurrentUser } from "@/auth/providers/user-context-provider";
import { LogoMark } from "@/components/logo-mark";
import { AgentAvatar } from "@/features/agents/components/agent-avatar";
import { useAgent } from "@/features/agents/hooks/use-agent";
import type { Agent } from "@/features/agents/schemas";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

import { ConnectionLinkFlow } from "./connection-link-flow";
import { Link } from "@/shared/link";
import { agentConfigurationLink } from "@/features/agents/links";

const routeApi = getRouteApi("/_app/connect/$orgId/$agentId");

/** Who asked for this, and the one way from here to the rest of the Agent's integrations. */
function AgentCard({ agent }: { agent: Agent }) {
  const { organizations } = useOrganizationContext();
  const organization = organizations.find((org) => org.id === agent.organizationId);
  return (
    <Link
      {...agentConfigurationLink(agent.organizationId, agent.id, "keys")}
      className="flex items-center gap-3 rounded-xl border p-2.5 no-underline transition-colors hover:bg-[var(--bg-soft)]"
      style={{ borderColor: "var(--line)", color: "var(--ink)" }}
      aria-label={`Open ${agent.name}'s integrations in Agent Barn`}
    >
      <AgentAvatar agent={agent} size="sm" />
      <span className="min-w-0 flex-1">
        <span className="block truncate font-semibold">{agent.name}</span>
        {organization && (
          <span className="block truncate text-[13px]" style={{ color: "var(--ink-3)" }}>
            {organization.name}
          </span>
        )}
      </span>
      <span
        className="inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-[13px] font-medium"
        style={{ borderColor: "var(--line-strong)", background: "var(--bg-elev)", color: "var(--ink-2)" }}
      >
        <Plug aria-hidden className="size-3.5" />
        Integrations
        <ExternalLink aria-hidden className="size-3" style={{ color: "var(--ink-4)" }} />
      </span>
    </Link>
  );
}

/**
 * Where an Agent sends a person to add, or replace the credential of, one of its Custom API
 * connections, so the credential is never typed into a chat. It stands alone, without the
 * dashboard's shell.
 */
export function ConnectionLinkPage({ agentId }: { agentId: string }) {
  const search = routeApi.useSearch();
  const { user } = useCurrentUser();
  const { agent } = useAgent(agentId);
  const body = (
    <ConnectionLinkFlow
      agentId={agentId}
      target={{ connection: search.connection ?? null, name: search.name ?? null, baseUrl: search.base_url ?? null }}
    />
  );

  return (
    <div className="flex min-h-svh flex-col" style={{ background: "var(--bg)", color: "var(--ink)" }}>
      <header className="flex items-center gap-2 px-4 py-4 sm:px-8 sm:py-6">
        <LogoMark size={18} />
        <span className="text-sm font-semibold" style={{ color: "var(--ink-2)" }}>
          Agent Barn
        </span>
      </header>
      <main className="flex flex-1 justify-center px-4 pb-8 pt-2 sm:pt-10">
        <div className="flex w-full max-w-[460px] flex-col gap-6">
          {agent && <AgentCard agent={agent} />}
          {body}
        </div>
      </main>
      <footer className="px-4 py-6 text-center text-[13px]" style={{ color: "var(--ink-4)" }}>
        Signed in as {user.email}
      </footer>
    </div>
  );
}
