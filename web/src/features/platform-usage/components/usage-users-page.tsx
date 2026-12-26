import { useCallback } from "react";
import { getRouteApi } from "@tanstack/react-router";
import { Loader2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";

import { usePlatformUsage } from "../hooks/use-platform-usage";
import type { UsagePeriod } from "../schemas";
import type { OwnerFilters } from "../utils";
import { UsageOwnersTable } from "./usage-owners-table";
import { UsagePageHeader } from "./usage-page-header";
import { UsagePeriodControls } from "./usage-period-filter";

const route = getRouteApi("/_app/dashboard/platform/usage/users");

/** Each user who owns an Organization, and what those Organizations spent. */
export function UsageUsersPage() {
  const { period, from, to, user, spent } = route.useSearch();
  const navigate = route.useNavigate();
  const { usage, isLoading, isFetching, error, refetch } = usePlatformUsage(period, from, to);

  const setFilters = useCallback(
    (change: Partial<OwnerFilters>) =>
      void navigate({
        replace: true,
        search: (prev) => ({
          ...prev,
          ...("query" in change ? { user: change.query } : {}),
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
      <UsagePageHeader title="Users">
        Spend of the organizations each user owns. Spend is recorded per organization and agent, not per person.
      </UsagePageHeader>
      {isLoading || (error && !usage) ? (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2.5">{periodControls}</div>
          {isLoading ? (
            <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
              <Loader2 size={15} className="animate-spin" aria-hidden /> Loading users…
            </div>
          ) : (
            <AppErrorState error={error} title="We couldn't load usage" onRetry={() => void refetch()} />
          )}
        </>
      ) : usage ? (
        <UsageOwnersTable
          owners={usage.owners}
          filters={{ query: user, spentOnly: spent }}
          onFiltersChange={setFilters}
          period={periodControls}
          isRefreshing={isFetching && !isLoading}
        />
      ) : null}
    </div>
  );
}
