import { useCallback } from "react";
import { getRouteApi } from "@tanstack/react-router";
import { Loader2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { formatSpend } from "@/features/costs/format";

import { usePlatformUsage } from "../hooks/use-platform-usage";
import type { UsagePeriod } from "../schemas";
import type { OrganizationFilters } from "../utils";
import { UsageOrganizationsTable } from "./usage-organizations-table";
import { UsagePageHeader } from "./usage-page-header";
import { UsagePeriodFilter } from "./usage-period-filter";

const route = getRouteApi("/_app/dashboard/platform/usage/organizations");

/** Every Organization's spend, credit and balance: searchable, filterable and exportable. */
export function UsageOrganizationsPage() {
  const { period, from, to, org, billing, spent } = route.useSearch();
  const navigate = route.useNavigate();
  const { usage, isLoading, isFetching, error, refetch } = usePlatformUsage(period, from, to);

  // Replace, so typing a search doesn't fill the history.
  const setFilters = useCallback(
    (change: Partial<OrganizationFilters>) =>
      void navigate({
        replace: true,
        search: (prev) => ({
          ...prev,
          ...("query" in change ? { org: change.query } : {}),
          ...("billing" in change ? { billing: change.billing } : {}),
          ...("spentOnly" in change ? { spent: change.spentOnly } : {}),
        }),
      }),
    [navigate],
  );

  return (
    <div>
      <UsagePageHeader title="Organizations">
        What each organization spent in the period, and the credit it has bought and has left.
      </UsagePageHeader>
      <UsagePeriodFilter
        period={period}
        from={from}
        to={to}
        isRefreshing={isFetching && !isLoading}
        onPeriodChange={(next: UsagePeriod) =>
          void navigate({ search: (prev) => ({ ...prev, period: next, from: undefined, to: undefined }) })
        }
        onRangeChange={(nextFrom, nextTo) =>
          void navigate({
            search: (prev) => ({ ...prev, period: "custom", from: nextFrom || undefined, to: nextTo || undefined }),
          })
        }
      />
      {isLoading ? (
        <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          <Loader2 size={15} className="animate-spin" aria-hidden /> Loading organizations…
        </div>
      ) : error ? (
        <AppErrorState error={error} title="We couldn't load usage" onRetry={() => void refetch()} />
      ) : usage ? (
        <>
          <UsageOrganizationsTable
            organizations={usage.organizations}
            filters={{ query: org, billing, spentOnly: spent }}
            onFiltersChange={setFilters}
          />
          <p className="m-0 text-[12.5px]" style={{ color: "var(--ink-4)" }} data-testid="usage-unattributed">
            Unattributed, spend no organization could be named for: {formatSpend(usage.unattributed.periodSpend)} in the
            period ({usage.unattributed.periodCalls.toLocaleString()} calls),{" "}
            {formatSpend(usage.unattributed.totalSpend)} in total. It is in the platform total but in no row.
          </p>
        </>
      ) : null}
    </div>
  );
}
