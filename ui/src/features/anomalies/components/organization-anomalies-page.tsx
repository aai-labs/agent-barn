"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { parseAsString, parseAsStringEnum, useQueryStates } from "nuqs";

import { AppErrorState } from "@/components/app-error-state";
import { useAllAgents } from "@/features/agents/hooks/use-all-agents";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { TaskFilterSelect } from "@/features/tasks/components/task-filter-select";

import { useOrganizationAnomalies } from "../hooks/use-agent-anomalies";
import { useAnomalyDetection } from "../hooks/use-anomaly-detection";
import { useAnomalyAvailability } from "../hooks/use-anomaly-availability";
import { AnomalySeveritySchema, type AnomalySeverity } from "../schemas";
import { REVIEW_FILTERS, SEVERITY_LABELS, type ReviewFilter } from "../utils";
import { AnomalyRow } from "./agent-anomalies-tab";

// "all" in the address means every status; no status means the default, what needs review.
const STATUS_CHOICES = ["resolved", "all"] as const;
const SEVERITIES = AnomalySeveritySchema.options;

function Muted({ children }: { children: React.ReactNode }) {
  return (
    <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
      {children}
    </p>
  );
}

/** Every Agent's flagged activity in one place, for the Organization's Owners and Admins. */
export function OrganizationAnomaliesPage() {
  const router = useRouter();
  const { selectedOrganization } = useOrganizationContext();
  // Owners and Admins, while the checks are on for the platform and in the tier.
  const availability = useAnomalyAvailability();
  const canRead = availability.activity;
  const [filters, setFilters] = useQueryStates(
    {
      agent: parseAsString,
      status: parseAsStringEnum([...STATUS_CHOICES]),
      severity: parseAsStringEnum<AnomalySeverity>([...SEVERITIES]),
    },
    { history: "replace", scroll: false },
  );
  const review: ReviewFilter | null = filters.status === "all" ? null : (filters.status ?? "unresolved");
  const { agents } = useAllAgents({ includeBots: true });
  const { settings } = useAnomalyDetection();
  const { anomalies, isLoading, error, refetch, hasMore, loadMore, isLoadingMore } = useOrganizationAnomalies({
    agentId: filters.agent,
    statuses: review ? REVIEW_FILTERS[review].statuses : [],
    severity: filters.severity,
  });

  useEffect(() => {
    // A Member who lands here (say, by switching Organizations on this page) goes home,
    // and so does anyone once the checks are off for the platform or left out of the tier.
    if (selectedOrganization && !availability.isLoading && !canRead) {
      router.replace(`/dashboard/${selectedOrganization.id}`);
    }
  }, [availability.isLoading, canRead, selectedOrganization, router]);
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
            onChange={(next) => void setFilters({ status: next === null ? "all" : next === "resolved" ? "resolved" : null })}
          />
          <TaskFilterSelect
            label="Severity"
            allLabel="Any severity"
            value={filters.severity}
            options={SEVERITIES.map((level) => ({ value: level, label: SEVERITY_LABELS[level].replace(" severity", "") }))}
            onChange={(next) => void setFilters({ severity: next as AnomalySeverity | null })}
          />
          <TaskFilterSelect
            label="Agent"
            allLabel="All agents"
            value={filters.agent}
            options={agents.map((agent) => ({ value: agent.id, label: agent.name }))}
            onChange={(agent) => void setFilters({ agent })}
          />
        </div>
      </div>
      {settings?.enabled === false && selectedOrganization && (
        <div className="mb-4 text-[0.86rem]" style={{ color: "var(--ink-2)" }}>
          Unusual activity checks are off for this organization.{" "}
          <Link className="underline" href={`/dashboard/${selectedOrganization.id}/settings?tab=unusual-activity`}>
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
                      href={`/dashboard/${selectedOrganization?.id}/agents/${anomaly.agentId}?tab=unusual-activity`}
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
