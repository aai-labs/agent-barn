import { getRouteApi } from "@tanstack/react-router";
import { useCallback, useMemo } from "react";
import { RefreshCw } from "lucide-react";

import { OrganizationCombobox } from "@/components/organization-combobox";
import { scrollPageToTop } from "@/features/navigation/page-scroll";

import { formatSpend } from "../format";
import {
  usePlatformCostFilterOptions,
  usePlatformCostOrganizations,
  usePlatformCostSummary,
  usePlatformCosts,
  usePlatformMonthlyCosts,
} from "../hooks/use-platform-costs";
import type { CostFilters } from "../utils";
import { CostChartsPanel } from "./cost-charts-panel";
import { CostFilterBar } from "./cost-filter-bar";
import { CostList } from "./cost-list";
import { CostSummaryCards, StatCard } from "./cost-summary-cards";
import { MonthlyCosts } from "./monthly-costs";
import { OpenRouterCreditsCard, OpenRouterCreditsWarning } from "./openrouter-credits";
import { OrganizationsBySpend } from "./organizations-by-spend";

const routeApi = getRouteApi("/_app/dashboard/platform/costs");

export function PlatformCostsPage() {
  const search = routeApi.useSearch();
  const navigate = routeApi.useNavigate();
  const setUrlFilters = useCallback(
    (patch: Partial<typeof search>) =>
      void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true, resetScroll: false }),
    [navigate],
  );
  const urlFilters = useMemo(
    () => ({
      q: search.q ?? "",
      orgId: search.orgId ?? "",
      orgName: search.orgName ?? "",
      agentId: search.agentId ?? "",
      model: search.model ?? "",
      from: search.from ?? "",
      to: search.to ?? "",
      sort: search.sort,
    }),
    [search],
  );

  const filters: CostFilters = useMemo(
    () => ({
      search: urlFilters.q || undefined,
      organizationId: urlFilters.orgId || undefined,
      agentId: urlFilters.agentId || undefined,
      model: urlFilters.model || undefined,
      fromDate: urlFilters.from || undefined,
      toDate: urlFilters.to || undefined,
      sort: urlFilters.sort,
    }),
    [urlFilters],
  );

  const hasActiveFilters = !!(
    filters.search ||
    filters.organizationId ||
    filters.agentId ||
    filters.model ||
    filters.fromDate ||
    filters.toDate
  );

  const { summary, isLoading: isLoadingSummary, refetch: refetchSummary } = usePlatformCostSummary(filters);
  const { agentOptions, modelOptions } = usePlatformCostFilterOptions(filters);
  const { organizations } = usePlatformCostOrganizations(filters);
  const monthly = usePlatformMonthlyCosts(filters);
  const { refetch: refetchMonthly } = monthly;
  const {
    records,
    total,
    isLoading,
    isFetchingNextPage,
    isFetchingNextPageError,
    hasNextPage,
    fetchNextPage,
    error,
    refetch,
  } = usePlatformCosts(filters);

  const handleChange = useCallback(
    (key: keyof typeof urlFilters, value: string | null) => {
      setUrlFilters({ [key]: value || undefined });
    },
    [setUrlFilters],
  );

  const handleOrganizationChange = useCallback(
    (organization: { id: string; name: string } | null) => {
      // Clearing the agent alongside it: the agent list is scoped by
      // organization, so a held-over selection would filter to an agent that is
      // no longer in the options and the table would read as empty for no
      // visible reason.
      setUrlFilters({
        orgId: organization?.id,
        orgName: organization?.name,
        agentId: undefined,
      });
    },
    [setUrlFilters],
  );

  const handleDateRangeChange = useCallback(
    (from: string, to: string) => {
      setUrlFilters({ from: from || undefined, to: to || undefined });
    },
    [setUrlFilters],
  );

  const handleClear = useCallback(() => {
    setUrlFilters({
      q: undefined,
      orgId: undefined,
      orgName: undefined,
      agentId: undefined,
      model: undefined,
      from: undefined,
      to: undefined,
    });
  }, [setUrlFilters]);

  // Held stable so the memoised filter bar is not handed a fresh element tree
  // on every render, which would defeat the memo.
  const organizationFilter = useMemo(
    () => (
      <OrganizationCombobox
        organizationId={urlFilters.orgId || null}
        organizationName={urlFilters.orgName || null}
        onChange={handleOrganizationChange}
      />
    ),
    [urlFilters.orgId, urlFilters.orgName, handleOrganizationChange],
  );

  const handleRefresh = useCallback(() => {
    void refetchSummary();
    void refetchMonthly();
    void refetch();
    scrollPageToTop();
  }, [refetchSummary, refetchMonthly, refetch]);

  return (
    <div>
      <div className="flex flex-wrap items-start justify-between gap-3 mb-7">
        <div>
          <h1 className="text-[28px] font-semibold tracking-tight m-0 mb-1" style={{ color: "var(--ink)" }}>
            Platform Costs
          </h1>
          <p className="text-[14px] m-0" style={{ color: "var(--ink-3)" }}>
            Model spend across every organization on the platform.
          </p>
        </div>
        <button className="af-btn flex-shrink-0" onClick={handleRefresh}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      {summary && <OpenRouterCreditsWarning summary={summary} />}

      <CostSummaryCards summary={summary} isLoading={isLoadingSummary} cardCount={8}>
        {summary && (
          <>
            <StatCard
              label="Burn rate"
              value={`${formatSpend(summary.dailyBurnRate)}/day`}
              hint="over this period"
              testId="cost-burn-rate"
            />
            <OpenRouterCreditsCard summary={summary} />
            <StatCard
              label="Unattributed"
              value={formatSpend(summary.unattributedSpend)}
              hint={`${summary.unattributedCalls.toLocaleString()} ${
                summary.unattributedCalls === 1 ? "call" : "calls"
              } with no agent`}
              testId="cost-unattributed"
            />
          </>
        )}
      </CostSummaryCards>

      <CostFilterBar
        values={urlFilters}
        agentOptions={agentOptions}
        modelOptions={modelOptions}
        onChange={handleChange}
        onDateRangeChange={handleDateRangeChange}
        hasActiveFilters={hasActiveFilters}
        onClear={handleClear}
        organizationFilter={organizationFilter}
      />

      <OrganizationsBySpend
        organizations={organizations}
        activeOrganizationId={urlFilters.orgId || null}
        onSelect={handleOrganizationChange}
      />

      <CostChartsPanel summary={summary} isLoading={isLoadingSummary} />

      <MonthlyCosts
        months={monthly.months}
        isLoading={monthly.isLoading}
        error={monthly.error}
        onRetry={() => void refetchMonthly()}
      />

      <p className="text-[13px] mb-3" style={{ color: "var(--ink-4)" }}>
        {total.toLocaleString()} {total === 1 ? "call" : "calls"}
      </p>

      <CostList
        records={records}
        isLoading={isLoading}
        error={isFetchingNextPageError ? undefined : error}
        onRetry={() => void refetch()}
        hasActiveFilters={hasActiveFilters}
        hasNextPage={hasNextPage}
        fetchNextPage={() => void fetchNextPage()}
        isFetchingNextPage={isFetchingNextPage}
        isFetchingNextPageError={isFetchingNextPageError}
        showOrganization
      />

      {isFetchingNextPageError && (
        <p className="py-4 text-center text-[13px]" style={{ color: "var(--err)" }}>
          Unable to load more calls.{" "}
          <button type="button" className="underline" onClick={() => void fetchNextPage()}>
            Try again
          </button>
        </p>
      )}
    </div>
  );
}
