import { getRouteApi, useCanGoBack, useRouter } from "@tanstack/react-router";
import { ChevronLeft, Loader2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { KIND_LABEL, formatDate, signedUsd } from "@/features/billing/format";
import { CreditKindSchema } from "@/features/billing/schemas";
import { StatCard } from "@/features/costs/components/cost-summary-cards";
import { formatModelLabel, formatSpend } from "@/features/costs/format";
import { Link } from "@/shared/link";

import { useOrganizationUsage } from "../hooks/use-platform-usage";
import type { OrganizationDetail, UsagePeriod } from "../schemas";
import { MonthlySpendChart } from "./monthly-spend-chart";
import { BalanceCell, ChangeLabel, OrganizationBadges, SpendCell } from "./usage-cells";
import { previousWindowLabel, UsagePeriodControls } from "./usage-period-filter";

const route = getRouteApi("/_app/dashboard/platform/usage/organizations/$organizationId");

/** One Organization's usage: what it spent and on what, how that is changing, and its credit. */
export function UsageOrganizationPage() {
  const { organizationId } = route.useParams();
  const { period, from, to } = route.useSearch();
  const navigate = route.useNavigate();
  const { detail, isLoading, isFetching, error, refetch } = useOrganizationUsage(organizationId, period, from, to);
  const router = useRouter();
  const canGoBack = useCanGoBack();

  const controls = (
    <div className="mb-5 flex flex-wrap items-center gap-2.5">
      <UsagePeriodControls
        period={period}
        from={from}
        to={to}
        onPeriodChange={(next: UsagePeriod) =>
          void navigate({ search: (prev) => ({ ...prev, period: next, from: undefined, to: undefined }) })
        }
        onRangeChange={(nextFrom, nextTo) =>
          void navigate({
            search: (prev) => ({
              ...prev,
              period: "custom",
              from: nextFrom || undefined,
              to: nextTo || undefined,
            }),
          })
        }
      />
      {isFetching && !isLoading && <Loader2 size={15} className="animate-spin" aria-label="Refreshing" />}
    </div>
  );

  return (
    <div>
      {/* Back returns to the list as it was left, its period and filters included; opened
          directly, it goes to the Organizations list. */}
      <Link
        to="/dashboard/platform/usage/organizations"
        onClick={(event) => {
          if (!canGoBack) return;
          event.preventDefault();
          router.history.back();
        }}
        className="mb-5 inline-flex items-center gap-1 text-[13px] hover:underline"
        style={{ color: "var(--ink-3)" }}
      >
        <ChevronLeft size={14} aria-hidden /> {canGoBack ? "Back" : "Organizations"}
      </Link>

      {detail ? <Header detail={detail} /> : null}
      {controls}
      {isLoading ? (
        <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          <Loader2 size={15} className="animate-spin" aria-hidden /> Loading organization…
        </div>
      ) : error && !detail ? (
        <AppErrorState error={error} title="We couldn't load this organization" onRetry={() => void refetch()} />
      ) : detail ? (
        <>
          <Figures detail={detail} />
          <MonthlySpendChart
            monthly={detail.monthly}
            description="The last 12 months by UTC calendar month, the five agents that spent most named. This month is to date."
          />
          <div className="mb-6 grid gap-6 xl:grid-cols-2">
            <Agents detail={detail} />
            <Models detail={detail} />
          </div>
          <CreditHistory detail={detail} />
        </>
      ) : null}
    </div>
  );
}

function Header({ detail }: { detail: OrganizationDetail }) {
  const { organization: row } = detail;
  const facts = [
    row.owner ? `Owner ${row.owner.fullName ? `${row.owner.fullName} (${row.owner.email})` : row.owner.email}` : null,
    detail.createdAt ? `created ${formatDate(detail.createdAt)}` : null,
    detail.tierName ? `${detail.tierName} tier` : null,
    row.exists ? `${detail.liveAgents} ${detail.liveAgents === 1 ? "agent" : "agents"}` : null,
    row.exists ? `${detail.members} ${detail.members === 1 ? "member" : "members"}` : null,
  ].filter(Boolean);
  return (
    <div className="mb-6">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="m-0 text-[2rem] font-semibold tracking-[-0.025em]" style={{ color: "var(--ink)" }}>
          {row.organizationName}
        </h1>
        <OrganizationBadges row={row} />
      </div>
      <p className="mb-0 mt-1 text-[0.9rem]" style={{ color: "var(--ink-3)" }}>
        {row.exists ? facts.join(" · ") : "Deleted. Its spend is read from the cost records it left."}
      </p>
    </div>
  );
}

function Figures({ detail }: { detail: OrganizationDetail }) {
  const { organization: row } = detail;
  const against = `vs ${previousWindowLabel(detail.fromDate, detail.toDate)}`;
  return (
    <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="usage-organization-figures">
      <StatCard label="Spend in period" value={formatSpend(row.periodSpend)} testId="usage-organization-spend">
        <p className="m-0 mt-0.5 text-[12px]" style={{ color: "var(--ink-3)" }}>
          {row.previousPeriodSpend === 0 ? (
            `None in ${against.slice(3)}`
          ) : (
            <>
              <ChangeLabel current={row.periodSpend} previous={row.previousPeriodSpend} /> {against}
            </>
          )}
        </p>
      </StatCard>
      <StatCard label="Calls in period" value={row.periodCalls.toLocaleString()} />
      <StatCard
        label="Spend to date"
        value={formatSpend(row.totalSpend)}
        hint={row.lastActivityAt ? `Last call ${formatDate(row.lastActivityAt)}` : "No calls yet"}
      />
      <div className="af-card px-4 py-3.5" data-testid="usage-organization-balance">
        <p className="m-0 mb-1 text-[12px]" style={{ color: "var(--ink-3)" }}>
          Balance
        </p>
        <div className="text-[20px]">
          <BalanceCell row={row} align="start" showGranted={false} />
        </div>
        {row.creditGrantedUsd !== null && (
          <p className="m-0 mt-1 text-[12px]" style={{ color: "var(--ink-3)" }}>
            {formatSpend(row.creditGrantedUsd)} granted · {formatSpend(row.creditPurchasedUsd)} bought
          </p>
        )}
      </div>
    </div>
  );
}

function Agents({ detail }: { detail: OrganizationDetail }) {
  const largest = Math.max(0, ...detail.agents.map((agent) => agent.periodSpend));
  return (
    <section className="af-card p-4" aria-labelledby="usage-agents-heading">
      <h2 id="usage-agents-heading" className="m-0 mb-3 text-[14px] font-semibold" style={{ color: "var(--ink)" }}>
        Agents in the period
      </h2>
      {detail.agents.length === 0 ? (
        <p className="m-0 py-4 text-[13px]" style={{ color: "var(--ink-3)" }}>
          No agent spent in this period.
        </p>
      ) : (
        <table className="w-full border-collapse text-[13px]" data-testid="usage-organization-agents">
          <thead>
            <tr className="text-[12px]" style={{ color: "var(--ink-3)" }}>
              <th scope="col" className="pb-2 text-left font-medium">
                Agent
              </th>
              <th scope="col" className="pb-2 text-right font-medium">
                Spend
              </th>
              <th scope="col" className="pb-2 pl-4 text-right font-medium">
                Calls
              </th>
            </tr>
          </thead>
          <tbody>
            {detail.agents.map((agent) => (
              <tr key={agent.agentId ?? agent.agentName} style={{ borderTop: "1px solid var(--line)" }}>
                <td className="py-2.5 pr-3" style={{ color: agent.agentId ? "var(--ink)" : "var(--ink-3)" }}>
                  {agent.agentName}
                </td>
                <td className="py-2.5">
                  <SpendCell spend={agent.periodSpend} previous={agent.previousPeriodSpend} largest={largest} />
                </td>
                <td className="py-2.5 pl-4 text-right tabular-nums" style={{ color: "var(--ink-3)" }}>
                  {agent.calls.toLocaleString()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function Models({ detail }: { detail: OrganizationDetail }) {
  const total = detail.models.reduce((sum, model) => sum + model.periodSpend, 0);
  return (
    <section className="af-card p-4" aria-labelledby="usage-models-heading">
      <h2 id="usage-models-heading" className="m-0 mb-3 text-[14px] font-semibold" style={{ color: "var(--ink)" }}>
        Models in the period
      </h2>
      {detail.models.length === 0 ? (
        <p className="m-0 py-4 text-[13px]" style={{ color: "var(--ink-3)" }}>
          No model calls in this period.
        </p>
      ) : (
        <table className="w-full border-collapse text-[13px]" data-testid="usage-organization-models">
          <thead>
            <tr className="text-[12px]" style={{ color: "var(--ink-3)" }}>
              <th scope="col" className="pb-2 text-left font-medium">
                Model
              </th>
              <th scope="col" className="pb-2 text-right font-medium">
                Spend
              </th>
              <th scope="col" className="pb-2 pl-4 text-right font-medium">
                Share
              </th>
              <th scope="col" className="pb-2 pl-4 text-right font-medium">
                Calls
              </th>
            </tr>
          </thead>
          <tbody>
            {detail.models.map((model) => {
              const share = total > 0 ? model.periodSpend / total : 0;
              return (
                <tr key={model.model} style={{ borderTop: "1px solid var(--line)" }}>
                  <td className="py-2.5 pr-3" style={{ color: "var(--ink)" }} title={model.model}>
                    {formatModelLabel(model.model)}
                  </td>
                  <td className="py-2.5 text-right font-medium tabular-nums">{formatSpend(model.periodSpend)}</td>
                  <td className="py-2.5 pl-4 text-right tabular-nums" style={{ color: "var(--ink-3)" }}>
                    {share < 0.01 ? "<1%" : `${Math.round(share * 100)}%`}
                  </td>
                  <td className="py-2.5 pl-4 text-right tabular-nums" style={{ color: "var(--ink-3)" }}>
                    {model.calls.toLocaleString()}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

function CreditHistory({ detail }: { detail: OrganizationDetail }) {
  if (detail.creditHistory.length === 0) return null;
  return (
    <section className="af-card mb-6 p-4" aria-labelledby="usage-credit-heading">
      <h2 id="usage-credit-heading" className="m-0 mb-3 text-[14px] font-semibold" style={{ color: "var(--ink)" }}>
        Credit history
      </h2>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-[13px]" data-testid="usage-organization-credit">
          <thead>
            <tr className="text-[12px]" style={{ color: "var(--ink-3)" }}>
              <th scope="col" className="pb-2 text-left font-medium">
                Date
              </th>
              <th scope="col" className="pb-2 text-left font-medium">
                What
              </th>
              <th scope="col" className="pb-2 text-right font-medium">
                Credit
              </th>
              <th scope="col" className="pb-2 pl-4 text-right font-medium">
                Paid
              </th>
            </tr>
          </thead>
          <tbody>
            {detail.creditHistory.map((entry, index) => {
              const kind = CreditKindSchema.safeParse(entry.kind);
              return (
                <tr key={`${entry.createdAt}-${index}`} style={{ borderTop: "1px solid var(--line)" }}>
                  <td className="py-2.5 pr-3 whitespace-nowrap">{formatDate(entry.createdAt)}</td>
                  <td className="py-2.5 pr-3">{kind.success ? KIND_LABEL[kind.data] : entry.kind}</td>
                  <td className="py-2.5 text-right tabular-nums">{signedUsd(entry.creditUsd)}</td>
                  <td className="py-2.5 pl-4 text-right tabular-nums" style={{ color: "var(--ink-3)" }}>
                    {entry.amountPaidUsd === null ? "—" : formatSpend(entry.amountPaidUsd)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
