import { Link } from "@/shared/link";
import { ArrowLeft } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { CommunicationConnectionDiagnostics } from "@/features/communication-connections/components/communication-connection-diagnostics";
import { useCommunicationConnections } from "@/features/communication-connections/hooks/use-communication-connections";

import { useAgent } from "../hooks/use-agent";
import { canAgent } from "../utils";
import { agentConfigurationLink } from "@/features/agents/links";

function formatPlatformLabel(value: string): string {
  return value
    .replace(/_/g, " ")
    .toLowerCase()
    .replace(/(^|\s)\S/g, (character) => character.toUpperCase());
}

export function AgentCommunicationConnectionDetailPage({
  agentId,
  connectionId,
}: {
  agentId: string;
  connectionId: string;
}) {
  const { agent, isLoading: isLoadingAgent, error: agentError, refetch: refetchAgent } = useAgent(agentId);
  const connections = useCommunicationConnections(agentId);

  if (isLoadingAgent || connections.isPending) {
    return (
      <div className="animate-pulse">
        <div className="h-6 w-56 rounded-lg" style={{ background: "var(--bg-soft)" }} />
        <div className="mt-6 h-96 rounded-2xl" style={{ background: "var(--bg-soft)" }} />
      </div>
    );
  }

  if (agentError || !agent) {
    return (
      <div>
        <AppErrorState error={agentError} title="We couldn't load this agent" onRetry={() => void refetchAgent()} />
      </div>
    );
  }

  if (connections.error) {
    return (
      <div>
        <AppErrorState
          error={connections.error}
          title="We couldn't load this connection"
          onRetry={() => void connections.refetch()}
        />
      </div>
    );
  }

  const connection = connections.data?.find((candidate) => candidate.id === connectionId);
  if (!connection) {
    return (
      <div>
        <h1 className="m-0 text-2xl font-semibold" style={{ color: "var(--ink)" }}>
          Connection not found
        </h1>
        <p style={{ color: "var(--ink-3)" }}>
          This messaging connection is unavailable or you no longer have access to it.
        </p>
      </div>
    );
  }

  return (
    <div style={{ background: "var(--bg)" }}>
      <div>
        <Link
          {...agentConfigurationLink(agent.organizationId, agent.id, "channels")}
          className="mb-6 inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[0.8125rem] transition-colors hover:bg-[var(--bg-soft)]"
          style={{ color: "var(--ink-3)" }}
        >
          <ArrowLeft size={14} /> Back to messaging connections
        </Link>
        <h1 className="m-0 text-[2rem] font-semibold tracking-[-0.025em]" style={{ color: "var(--ink)" }}>
          {connection.displayName}
        </h1>
        <p className="mb-0 mt-1 text-[0.9rem]" style={{ color: "var(--ink-3)" }}>
          Communication details and recovery controls for {agent.name}.
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs" style={{ color: "var(--ink-3)" }}>
          <span
            className="rounded-full px-2 py-1 font-medium"
            style={{ background: "var(--bg-soft)", color: "var(--ink-2)" }}
          >
            {formatPlatformLabel(connection.platformKey)}
          </span>
          {connection.externalIdentity && (
            <span
              className="rounded-full px-2 py-1"
              style={{ border: "1px solid var(--line)", background: "var(--bg-elev)" }}
            >
              Provider identity: {connection.externalIdentity}
            </span>
          )}
          <span
            className="rounded-full px-2 py-1"
            style={{ border: "1px solid var(--line)", background: "var(--bg-elev)" }}
          >
            {connection.enabled ? "Enabled" : "Disabled"}
          </span>
        </div>
        <CommunicationConnectionDiagnostics
          agentId={agent.id}
          connection={connection}
          canEdit={canAgent(agent, "agent.update")}
          alwaysExpanded
        />
      </div>
    </div>
  );
}
