import { getRouteApi } from "@tanstack/react-router";
import { Loader2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { StatCard } from "@/features/costs/components/cost-summary-cards";
import { formatChange, formatSpend, spendChange } from "@/features/costs/format";
import { Link } from "@/shared/link";

import { useMonthlyUsage } from "../hooks/use-monthly-usage";
import { usePlatformUsage } from "../hooks/use-platform-usage";
import type { PlatformUsage, UsageOrganization, UsagePeriod } from "../schemas";
import { LOW_CREDIT_SHARE, lowCreditOrganizations, topSpenders } from "../utils-overview";
import { MonthlySpendChart } from "./monthly-spend-chart";
import { BalanceBadge } from "./usage-cells";
import { UsagePageHeader } from "./usage-page-header";
import { previousWindowLabel, UsagePeriodFilter } from "./usage-period-filter";

const route = getRouteApi("/_app/dashboard/platform/usage/");

/** The Usage Overview: the period's headline figures against the window before, spend per
 *  month, who spends most, and who is running out of credit. */
export function UsageOverviewPage() {
  const { period, from, to } = route.useSearch();
  const navigate = route.useNavigate();
  const { usage, isLoading, isFetching, error, refetch } = usePlatformUsage(period, from, to);
  const { monthly, isLoading: monthlyLoading, error: monthlyError, refetch: refetchMonthly } = useMonthlyUsage();

  return (
    <div>
      <UsagePageHeader title="Usage">
        Model spend in US dollars across the platform: how it is moving, who spends most, and who is running out of
        credit.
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
        <div className="mb-6 flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          <Loader2 size={15} className="animate-spin" aria-hidden /> Loading usage…
        </div>
      ) : error ? (
        <AppErrorState error={error} title="We couldn't load usage" onRetry={() => void refetch()} />
      ) : usage ? (
        <Totals usage={usage} />
      ) : null}

      {monthlyLoading ? (
        <div className="af-card mb-6 flex h-[320px] items-center justify-center gap-2 text-[0.84rem]">
          <Loader2 size={15} className="animate-spin" aria-hidden /> Loading monthly spend…
        </div>
      ) : monthlyError ? (
        <AppErrorState
          error={monthlyError}
          title="We couldn't load monthly spend"
          onRetry={() => void refetchMonthly()}
        />
      ) : monthly ? (
        <MonthlySpendChart monthly={monthly} />
      ) : null}

      {usage && (
        <div className="grid gap-6 lg:grid-cols-2">
          <TopSpenders usage={usage} />
          <LowCredit usage={usage} />
        </div>
      )}
    </div>
  );
}

function Totals({ usage }: { usage: PlatformUsage }) {
  const { totals } = usage;
  const against = `vs ${previousWindowLabel(usage.fromDate, usage.toDate)}`;
  const change = (current: number, previous: number) => {
    // Nothing before to compare with: say so rather than show a bare dash.
    if (previous === 0) return current === 0 ? `None, as in ${against.slice(3)}` : `None in ${against.slice(3)}`;
    return `${formatChange(spendChange(current, previous))} ${against}`;
  };
  return (
    <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="usage-totals">
      <StatCard
        label="Spend in period"
        value={formatSpend(totals.periodSpend)}
        hint={change(totals.periodSpend, totals.previous.periodSpend)}
        testId="usage-period-spend"
      />
      <StatCard
        label="Credit sold in period"
        value={formatSpend(totals.creditSoldUsd)}
        hint={change(totals.creditSoldUsd, totals.previous.creditSoldUsd)}
        testId="usage-credit-sold"
      />
      <StatCard
        label="Amount paid in period"
        value={formatSpend(totals.amountPaidUsd)}
        hint={change(totals.amountPaidUsd, totals.previous.amountPaidUsd)}
        testId="usage-amount-paid"
      />
      <StatCard
        label="Combined balance"
        value={formatSpend(totals.balanceUsd)}
        hint="Organizations on credit, today"
        testId="usage-balance"
      />
    </div>
  );
}

function OrganizationLink({ row }: { row: UsageOrganization }) {
  return (
    <Link
      to="/dashboard/platform/usage/organizations/$organizationId"
      params={{ organizationId: row.organizationId }}
      className="block truncate font-medium hover:underline"
      style={{ color: "var(--ink)" }}
    >
      {row.organizationName}
    </Link>
  );
}

function TopSpenders({ usage }: { usage: PlatformUsage }) {
  const rows = topSpenders(usage.organizations);
  const total = usage.totals.periodSpend;
  return (
    <section className="af-card p-4" aria-labelledby="usage-top-heading">
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 id="usage-top-heading" className="m-0 text-[14px] font-semibold" style={{ color: "var(--ink)" }}>
          Top organizations in the period
        </h2>
        <Link to="/dashboard/platform/usage/organizations" className="text-[12.5px] hover:underline">
          All organizations
        </Link>
      </div>
      {rows.length === 0 ? (
        <p className="m-0 py-4 text-[13px]" style={{ color: "var(--ink-3)" }}>
          No organization spent in this period.
        </p>
      ) : (
        <ol className="m-0 flex list-none flex-col p-0" data-testid="usage-top-organizations">
          {rows.map((row) => {
            const share = total > 0 ? row.periodSpend / total : 0;
            return (
              <li
                key={row.organizationId}
                className="grid grid-cols-[minmax(0,1fr)_auto_3.5rem] items-center gap-3 py-1.5 text-[13px]"
                style={{ borderTop: "1px solid var(--line)" }}
              >
                <div className="min-w-0">
                  <OrganizationLink row={row} />
                  <div className="truncate text-[12px]" style={{ color: "var(--ink-3)" }}>
                    {row.owner?.email ?? "No owner"}
                  </div>
                </div>
                <span className="tabular-nums" style={{ color: "var(--ink)" }}>
                  {formatSpend(row.periodSpend)}
                </span>
                <span className="text-right tabular-nums" style={{ color: "var(--ink-3)" }}>
                  {share < 0.01 ? "<1%" : `${Math.round(share * 100)}%`}
                </span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

function LowCredit({ usage }: { usage: PlatformUsage }) {
  const rows = lowCreditOrganizations(usage.organizations);
  return (
    <section className="af-card p-4" aria-labelledby="usage-low-credit-heading">
      <h2 id="usage-low-credit-heading" className="m-0 text-[14px] font-semibold" style={{ color: "var(--ink)" }}>
        Running low on credit
      </h2>
      <p className="m-0 mb-3 mt-0.5 text-[12px]" style={{ color: "var(--ink-3)" }}>
        Organizations on credit with {Math.round(LOW_CREDIT_SHARE * 100)}% or less of their credit left, lowest first.
      </p>
      {rows.length === 0 ? (
        <p className="m-0 py-4 text-[13px]" style={{ color: "var(--ink-3)" }}>
          No organization on credit is running low.
        </p>
      ) : (
        <ol className="m-0 flex list-none flex-col p-0" data-testid="usage-low-credit">
          {rows.map((row) => (
            <li
              key={row.organizationId}
              className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 py-1.5 text-[13px]"
              style={{ borderTop: "1px solid var(--line)" }}
            >
              <div className="min-w-0">
                <OrganizationLink row={row} />
                <div className="truncate text-[12px]" style={{ color: "var(--ink-3)" }}>
                  {row.owner?.email ?? "No owner"}
                </div>
              </div>
              <span className="flex items-center justify-end gap-1.5 text-right tabular-nums">
                <BalanceBadge row={row} />
                <span style={{ color: (row.balanceUsd ?? 0) <= 0 ? "var(--err)" : "var(--ink)" }}>
                  {formatSpend(row.balanceUsd ?? 0)}
                </span>
                <span className="text-[12px]" style={{ color: "var(--ink-3)" }}>
                  of {formatSpend(row.creditGrantedUsd ?? 0)}
                </span>
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
