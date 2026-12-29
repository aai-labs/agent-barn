import { useEffect } from "react";
import { Loader2 } from "lucide-react";
import { getRouteApi } from "@tanstack/react-router";

import { AppErrorState } from "@/components/app-error-state";
import { useAllAgents } from "@/features/agents/hooks/use-all-agents";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { TaskFilterSelect } from "@/features/tasks/components/task-filter-select";

import { useOrganizationAnomalies } from "../hooks/use-agent-anomalies";
import { useAnomalyDetection } from "../hooks/use-anomaly-detection";
import { useAnomalyAvailability } from "../hooks/use-anomaly-availability";
import { AnomalySeveritySchema, type AnomalySeverity } from "../schemas";
import { REVIEW_FILTERS, SEVERITY_LABELS, paramFromReview, reviewFromParam } from "../utils";
import { AnomalyRow } from "./agent-anomalies-tab";
import { Link } from "@/shared/link";
import { organizationLink, organizationSettingsLink } from "@/features/organizations/links";
import { agentLink } from "@/features/agents/links";

const SEVERITIES = AnomalySeveritySchema.options;
const routeApi = getRouteApi("/_app/dashboard/$orgId/unusual-activity");

function Muted({ children }: { children: React.ReactNode }) {
  return (
    <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
      {children}
    </p>
  );
}

/** Every Agent's flagged activity in one place, for the Organization's Owners and Admins. */
export function OrganizationAnomaliesPage() {
  const { selectedOrganization } = useOrganizationContext();
  // Owners and Admins, while the checks are on for the platform and in the tier.
  const availability = useAnomalyAvailability();
  const canRead = availability.activity;
  const filters = routeApi.useSearch();
  const navigate = routeApi.useNavigate();
  const setFilters = (patch: Partial<typeof filters>) =>
    void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true, resetScroll: false });
  const review = reviewFromParam(filters.status);
  const { agents } = useAllAgents({ includeBots: true });
  const { settings } = useAnomalyDetection();
  const { anomalies, isLoading, error, refetch, hasMore, loadMore, isLoadingMore } = useOrganizationAnomalies({
    agentId: filters.agent ?? null,
    statuses: review ? REVIEW_FILTERS[review].statuses : [],
    severity: filters.severity ?? null,
  });

  useEffect(() => {
    // A Member who lands here (say, by switching Organizations on this page) goes home,
    // and so does anyone once the checks are off for the platform or left out of the tier.
    if (selectedOrganization && !availability.isLoading && !canRead) {
      void navigate({ ...organizationLink(selectedOrganization.id), replace: true });
    }
  }, [availability.isLoading, canRead, selectedOrganization, navigate]);
  if (!canRead) return null;

  const filtered = Boolean(filters.agent || filters.severity || filters.status);
  return (
    <div>
      <div className="mb-7 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="m-0 mb-1 text-[28px] font-semibold tracking-tight" style={{ color: "var(--ink)" }}>
            Unusual activity
          </h1>
          <p className="m-0 text-[14px]" style={{ color: "var(--ink-3)" }}>
            What your Agents did that was unusual for them, most recent first.
          </p>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <TaskFilterSelect
            label="Status"
            allLabel="Any status"
            value={review}
            options={Object.entries(REVIEW_FILTERS).map(([value, { label }]) => ({ value, label }))}
            onChange={(next) => setFilters({ status: paramFromReview(next) })}
          />
          <TaskFilterSelect
            label="Severity"
            allLabel="Any severity"
            value={filters.severity}
            options={SEVERITIES.map((level) => ({
              value: level,
              label: SEVERITY_LABELS[level].replace(" severity", ""),
            }))}
            onChange={(next) => setFilters({ severity: (next ?? undefined) as AnomalySeverity | undefined })}
          />
          <TaskFilterSelect
            label="Agent"
            allLabel="All agents"
            value={filters.agent}
            options={agents.map((agent) => ({ value: agent.id, label: agent.name }))}
            onChange={(agent) => setFilters({ agent: agent ?? undefined })}
          />
        </div>
      </div>
      {settings?.enabled === false && selectedOrganization && (
        <div className="mb-4 text-[0.86rem]" style={{ color: "var(--ink-2)" }}>
          Unusual activity checks are off for this organization.{" "}
          <Link className="underline" {...organizationSettingsLink(selectedOrganization.id, "unusual-activity")}>
            Turn them on in Settings
          </Link>
        </div>
      )}
      <section className="af-card overflow-hidden" aria-label="Flagged activity">
        {isLoading ? (
          <div className="flex items-center gap-2 px-5 py-4 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
            <Loader2 size={15} className="animate-spin" /> Loading flagged activity…
          </div>
        ) : error || !anomalies ? (
          <AppErrorState error={error} title="We couldn't load flagged activity" onRetry={() => void refetch()} />
        ) : anomalies.length === 0 ? (
          <div className="px-5 py-4">
            <Muted>{filtered ? "Nothing matches these filters." : "Nothing needs review."}</Muted>
          </div>
        ) : (
          <>
            <ul className="m-0 list-none p-0">
              {anomalies.map((anomaly) => (
                <AnomalyRow
                  key={anomaly.id}
                  anomaly={anomaly}
                  agentId={anomaly.agentId}
                  canReview={settings?.canManage ?? false}
                  agentLink={
                    <Link
                      className="mt-1 inline-block text-[0.84rem] underline"
                      style={{ color: "var(--ink-2)" }}
                      {...agentLink(selectedOrganization?.id ?? "", anomaly.agentId, "unusual-activity")}
                    >
                      {anomaly.agentName}
                    </Link>
                  }
                />
              ))}
            </ul>
            {hasMore && (
              <div className="border-t px-5 py-3" style={{ borderColor: "var(--line)" }}>
                <button
                  type="button"
                  className="af-btn af-btn-ghost af-btn-sm"
                  disabled={isLoadingMore}
                  onClick={() => void loadMore()}
                >
                  {isLoadingMore ? "Loading…" : "Load more"}
                </button>
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}
