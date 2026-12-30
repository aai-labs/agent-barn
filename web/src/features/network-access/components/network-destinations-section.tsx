import { useState } from "react";
import { Loader2, RefreshCw } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { Badge } from "@/components/badge";
import { SettingsSection } from "@/components/settings/settings-section";
import { agentLink } from "@/features/agents/links";
import { SKILL_PROVIDER_LABELS } from "@/features/skills/utils";
import { formatDate, formatRelativeTime } from "@/shared/date";
import { Link } from "@/shared/link";

import { useNetworkDestinations } from "../hooks/use-network-destinations";
import type { NetworkDestination } from "../schemas";

const DESCRIPTION =
  "Sites your Agents connected to in the last 30 days, most recent first. Counts and first seen cover those 30 days.";
const PROVIDER_LABELS: Record<string, string> = {
  ...SKILL_PROVIDER_LABELS,
  firecrawl: "Firecrawl",
  custom_api: "Custom API",
  mcp: "MCP server",
};

export function NetworkDestinationsSection({
  organizationId,
  watching,
}: {
  organizationId: string;
  watching: boolean;
}) {
  const { destinations, isLoading, error, refetch } = useNetworkDestinations();
  const [refreshing, setRefreshing] = useState(false);

  async function refresh() {
    setRefreshing(true);
    await refetch();
    setRefreshing(false);
  }

  return (
    <SettingsSection title="Destinations" description={DESCRIPTION}>
      <div className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="m-0 text-[0.95rem] font-semibold" style={{ color: "var(--ink)" }}>
              Destinations
            </h2>
            <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
              {DESCRIPTION}
            </p>
          </div>
          <button type="button" className="af-btn" disabled={isLoading || refreshing} onClick={() => void refresh()}>
            <RefreshCw size={14} className={refreshing ? "animate-spin" : undefined} /> Refresh
          </button>
        </div>
        {isLoading ? (
          <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
            <Loader2 size={15} className="animate-spin" /> Loading destinations…
          </div>
        ) : error || !destinations ? (
          <AppErrorState error={error} title="We couldn't load destinations" onRetry={() => void refetch()} />
        ) : destinations.items.length === 0 ? (
          <p className="m-0 text-[0.86rem]" style={{ color: "var(--ink-3)" }}>
            {watching
              ? "Nothing recorded yet. Sites appear here once a restarted Agent connects to them."
              : "Nothing recorded. Turn Watch on to see where your Agents connect."}
          </p>
        ) : (
          <>
            <DestinationsTable organizationId={organizationId} items={destinations.items} />
            {destinations.truncated && (
              <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
                Only the {destinations.items.length} most recent destinations are shown.
              </p>
            )}
          </>
        )}
      </div>
    </SettingsSection>
  );
}

function DestinationsTable({ organizationId, items }: { organizationId: string; items: NetworkDestination[] }) {
  return (
    <div className="overflow-hidden rounded-lg border">
      <table aria-label="Destinations" className="w-full table-fixed border-collapse text-sm">
        <thead className="hidden sm:table-header-group">
          <tr className="border-b text-left text-xs text-muted-foreground">
            <th className="px-3 py-2 font-medium">Site</th>
            <th className="w-36 px-3 py-2 font-medium">Agent</th>
            <th className="w-28 px-3 py-2 text-right font-medium">Connections</th>
            <th className="w-32 px-3 py-2 font-medium">First seen</th>
            <th className="w-32 px-3 py-2 font-medium">Last seen</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <DestinationRow
              key={[item.agentId, item.host, item.provider, item.route, item.outcome].join("|")}
              organizationId={organizationId}
              item={item}
            />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function DestinationRow({ organizationId, item }: { organizationId: string; item: NetworkDestination }) {
  const agent = (
    <Link {...agentLink(organizationId, item.agentId)} className="underline-offset-4 hover:underline">
      {item.agentName}
    </Link>
  );
  const firstSeen = <time dateTime={item.firstSeenAt}>{formatRelativeTime(item.firstSeenAt)}</time>;
  const lastSeen = <time dateTime={item.lastSeenAt}>{formatRelativeTime(item.lastSeenAt)}</time>;

  return (
    <tr className="border-b align-top last:border-b-0">
      <td className="min-w-0 px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium break-all">{item.host}</span>
          {item.outcome === "REFUSED" && <Badge variant="danger">Refused</Badge>}
        </div>
        {item.route === "GATEWAY" && (
          <div className="text-xs text-muted-foreground">
            Through {(item.provider && PROVIDER_LABELS[item.provider]) ?? "an integration"}
          </div>
        )}
        <div className="text-xs text-muted-foreground sm:hidden">
          {agent} · {item.connections.toLocaleString()} {item.connections === 1 ? "connection" : "connections"}
          <br />
          First seen {firstSeen} · last seen {lastSeen}
        </div>
      </td>
      <td className="hidden truncate px-3 py-2.5 sm:table-cell" title={item.agentName}>
        {agent}
      </td>
      <td className="hidden px-3 py-2.5 text-right tabular-nums sm:table-cell">{item.connections.toLocaleString()}</td>
      <td className="hidden px-3 py-2.5 sm:table-cell" title={formatDate(item.firstSeenAt)}>
        {firstSeen}
      </td>
      <td className="hidden px-3 py-2.5 sm:table-cell" title={formatDate(item.lastSeenAt)}>
        {lastSeen}
      </td>
    </tr>
  );
}
