import { useCallback } from "react";
import { getRouteApi } from "@tanstack/react-router";
import { Loader2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { DateRangePicker } from "@/components/date-range-picker";
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { StatCard } from "@/features/costs/components/cost-summary-cards";
import { formatSpend } from "@/features/costs/format";

import { usePlatformUsage } from "../hooks/use-platform-usage";
import { USAGE_PERIODS, type UsagePeriod } from "../schemas";
import type { OrganizationFilters, OwnerFilters } from "../utils";
import { UsageOrganizationsTable } from "./usage-organizations-table";
import { UsageOwnersTable } from "./usage-owners-table";

const route = getRouteApi("/_app/dashboard/platform/usage");

const PERIOD_LABEL: Record<UsagePeriod, string> = {
  month: "This month",
  "30d": "Last 30 days",
  custom: "Custom dates",
};

/**
 * Platform Usage: what each Organization spent, bought and has left, and what the
 * Organizations each user owns spent. Open to Platform Viewers as well as Platform
 * Administrators; it reads only aggregates, never conversations or chat identities.
 */
export function PlatformUsagePage() {
  const { period, from, to, org, billing, spent, user, userSpent } = route.useSearch();
  const navigate = route.useNavigate();
  const { usage, isLoading, isFetching, error, refetch } = usePlatformUsage(period, from, to);

  const setPeriod = (next: UsagePeriod) =>
    void navigate({ search: (prev) => ({ ...prev, period: next, from: undefined, to: undefined }) });
  // Filters live in the address, so a filtered view can be shared; replace, so typing
  // a search doesn't fill the history.
  const setOrganizationFilters = useCallback(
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
  const setOwnerFilters = useCallback(
    (change: Partial<OwnerFilters>) =>
      void navigate({
        replace: true,
        search: (prev) => ({
          ...prev,
          ...("query" in change ? { user: change.query } : {}),
          ...("spentOnly" in change ? { userSpent: change.spentOnly } : {}),
        }),
      }),
    [navigate],
  );
  const setRange = (nextFrom: string, nextTo: string) =>
    void navigate({
      search: (prev) => ({ ...prev, period: "custom", from: nextFrom || undefined, to: nextTo || undefined }),
    });

  return (
    <div>
      <div className="mb-6">
        <h1 className="m-0 text-[2rem] font-semibold tracking-[-0.025em]" style={{ color: "var(--ink)" }}>
          Usage
        </h1>
        <p className="mb-0 mt-1 text-[0.9rem]" style={{ color: "var(--ink-3)" }}>
          Model spend in US dollars, with credit bought and left, per organization and per owner. Totals cover the whole
          platform; the tables' footers total what their filters show.
        </p>
      </div>

      <div className="mb-5 flex flex-wrap items-center gap-2.5">
        <Select value={period} onValueChange={(value) => setPeriod(value as UsagePeriod)}>
          <SelectTrigger className="af-input !h-auto" style={{ width: "10rem" }} aria-label="Period">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectGroup>
              {USAGE_PERIODS.map((option) => (
                <SelectItem key={option} value={option}>
                  {PERIOD_LABEL[option]}
                </SelectItem>
              ))}
            </SelectGroup>
          </SelectContent>
        </Select>
        {period === "custom" && (
          <DateRangePicker
            from={from ?? ""}
            to={to ?? ""}
            onChange={setRange}
            placeholder="Pick dates"
            width="16rem"
            ariaLabel="Date range"
          />
        )}
        {isFetching && !isLoading && <Loader2 size={15} className="animate-spin" aria-label="Refreshing" />}
      </div>

      {isLoading ? (
        <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          <Loader2 size={15} className="animate-spin" aria-hidden /> Loading usage…
        </div>
      ) : error ? (
        <AppErrorState error={error} title="We couldn't load usage" onRetry={() => void refetch()} />
      ) : usage ? (
        <>
          <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="usage-totals">
            <StatCard
              label="Spend in period"
              value={formatSpend(usage.totals.periodSpend)}
              hint={`${usage.totals.periodCalls.toLocaleString()} calls`}
              testId="usage-period-spend"
            />
            <StatCard
              label="Credit sold in period"
              value={formatSpend(usage.totals.creditSoldUsd)}
              hint="Credit purchases"
              testId="usage-credit-sold"
            />
            <StatCard
              label="Amount paid in period"
              value={formatSpend(usage.totals.amountPaidUsd)}
              hint="Credit purchases, less refunds"
              testId="usage-amount-paid"
            />
            <StatCard
              label="Combined balance"
              value={formatSpend(usage.totals.balanceUsd)}
              hint="Organizations on credit, today"
              testId="usage-balance"
            />
          </div>

          <UsageOrganizationsTable
            organizations={usage.organizations}
            filters={{ query: org, billing, spentOnly: spent }}
            onFiltersChange={setOrganizationFilters}
          />
          <UsageOwnersTable
            owners={usage.owners}
            filters={{ query: user, spentOnly: userSpent }}
            onFiltersChange={setOwnerFilters}
          />

          <section className="af-card mb-6 p-4" aria-labelledby="usage-unattributed-heading">
            <h2
              id="usage-unattributed-heading"
              className="m-0 text-[14px] font-semibold"
              style={{ color: "var(--ink)" }}
            >
              Unattributed
            </h2>
            <p className="m-0 mt-0.5 text-[12px]" style={{ color: "var(--ink-4)" }}>
              Spend no organization could be named for. It is in the platform total above but in no row.
            </p>
            <p
              className="m-0 mt-2 text-[13px] tabular-nums"
              style={{ color: "var(--ink-2)" }}
              data-testid="usage-unattributed"
            >
              {formatSpend(usage.unattributed.periodSpend)} in period ({usage.unattributed.periodCalls.toLocaleString()}{" "}
              calls) · {formatSpend(usage.unattributed.totalSpend)} in total
            </p>
          </section>
        </>
      ) : null}
    </div>
  );
}
