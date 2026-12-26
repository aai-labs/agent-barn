import { useCallback } from "react";
import { getRouteApi } from "@tanstack/react-router";
import { Loader2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";

import { usePlatformUsage } from "../hooks/use-platform-usage";
import type { UsagePeriod } from "../schemas";
import type { OrganizationFilters } from "../utils";
import { UsageOrganizationsTable } from "./usage-organizations-table";
import { UsagePageHeader } from "./usage-page-header";
import { UsagePeriodControls } from "./usage-period-filter";

const route = getRouteApi("/_app/dashboard/platform/usage/organizations/");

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

  const periodControls = (
    <UsagePeriodControls
      period={period}
      from={from}
      to={to}
      onPeriodChange={(next: UsagePeriod) =>
        void navigate({ search: (prev) => ({ ...prev, period: next, from: undefined, to: undefined }) })
      }
      onRangeChange={(nextFrom, nextTo) =>
        void navigate({
          search: (prev) => ({ ...prev, period: "custom", from: nextFrom || undefined, to: nextTo || undefined }),
        })
      }
    />
  );

  return (
    <div>
      <UsagePageHeader title="Organizations">
        What each organization spent, how that is changing, and the credit it has bought and has left.
      </UsagePageHeader>
      {isLoading || (error && !usage) ? (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2.5">{periodControls}</div>
          {isLoading ? (
            <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
              <Loader2 size={15} className="animate-spin" aria-hidden /> Loading organizations…
            </div>
          ) : (
            <AppErrorState error={error} title="We couldn't load usage" onRetry={() => void refetch()} />
          )}
        </>
      ) : usage ? (
        <UsageOrganizationsTable
          usage={usage}
          filters={{ query: org, billing, spentOnly: spent }}
          onFiltersChange={setFilters}
          period={periodControls}
          isRefreshing={isFetching && !isLoading}
        />
      ) : null}
    </div>
  );
}
