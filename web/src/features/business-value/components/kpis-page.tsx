import { getRouteApi } from "@tanstack/react-router";
import { useCallback, useMemo } from "react";

import { DateRangePicker } from "@/components/date-range-picker";
import { formatWindowLabel } from "@/features/costs/format";
import { useRequireOrgManager } from "@/features/organizations/hooks/use-require-org-manager";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

import { useOrganizationActivity } from "../hooks/use-organization-activity";
import { useOrganizationValue } from "../hooks/use-organization-value";
import { costsHref, type KpiWindow } from "../utils";
import { AgentKpiTable } from "./agent-kpi-table";
import { KpiFootnotes } from "./kpi-footnotes";
import { KpiTiles } from "./kpi-tiles";
import { KpiTrendChart } from "./kpi-trend-chart";
import { ValueSettingsDialog } from "./value-settings-dialog";

export function KpisPage() {
  const canManage = useRequireOrgManager();

  if (!canManage) return null;

  return <KpiDashboard />;
}

const routeApi = getRouteApi("/_app/dashboard/$orgId/kpis");

function KpiDashboard() {
  const { selectedOrganization } = useOrganizationContext();
  const search = routeApi.useSearch();
  const navigate = routeApi.useNavigate();
  const urlFilters = useMemo(() => ({ from: search.from ?? "", to: search.to ?? "" }), [search.from, search.to]);

  const range: KpiWindow = useMemo(
    () => ({
      fromDate: urlFilters.from || undefined,
      toDate: urlFilters.to || undefined,
    }),
    [urlFilters],
  );

  const { value, valueError, refetchValue } = useOrganizationValue(range);
  const { activity, activityError, refetchActivity } = useOrganizationActivity(range);

  const handleDateRangeChange = useCallback(
    (from: string, to: string) => {
      void navigate({
        search: (prev) => ({ ...prev, from: from || undefined, to: to || undefined }),
        replace: true,
        resetScroll: false,
      });
    },
    [navigate],
  );

  const valueSource = { data: value, error: valueError, onRetry: () => void refetchValue() };
  const activitySource = {
    data: activity,
    error: activityError,
    onRetry: () => void refetchActivity(),
  };
  const echoed = value ?? activity;
  const isEmpty = value !== null && activity !== null && value.agents.length === 0 && activity.agents.length === 0;
  const orgBase = `/dashboard/${selectedOrganization?.id ?? ""}`;

  return (
    <div>
      <div className="flex flex-wrap items-start justify-between gap-3 mb-7">
        <div>
          <h1 className="text-[28px] font-semibold tracking-tight m-0 mb-1" style={{ color: "var(--ink)" }}>
            KPIs
          </h1>
          <p className="text-[14px] m-0" style={{ color: "var(--ink-3)" }}>
            The value your agents produce against what they cost, and how reliably they work.
          </p>
          <p className="text-[13px] m-0 mt-1" style={{ color: "var(--ink-4)" }} data-testid="kpi-window">
            {echoed ? formatWindowLabel(echoed.period, echoed.fromDate, echoed.toDate) : " "}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <DateRangePicker
            from={urlFilters.from}
            to={urlFilters.to}
            onChange={handleDateRangeChange}
            placeholder="Last 30 days"
            width="16rem"
            ariaLabel="Date range"
          />
          <ValueSettingsDialog />
        </div>
      </div>

      <KpiTiles
        value={valueSource}
        activity={activitySource}
        spendHref={costsHref(orgBase, urlFilters.from, urlFilters.to)}
      />

      {isEmpty ? (
        <KpiEmptyState />
      ) : (
        <>
          <KpiTrendChart value={valueSource} activity={activitySource} />

          <AgentKpiTable value={valueSource} activity={activitySource} />
        </>
      )}

      <KpiFootnotes value={valueSource} />
    </div>
  );
}

function KpiEmptyState() {
  return (
    <div className="af-card mb-6 px-6 py-10 text-center" data-testid="kpi-empty">
      <h2 className="m-0 mb-2 text-[15px] font-semibold" style={{ color: "var(--ink)" }}>
        No agent work in this period
      </h2>
      <p className="m-0 mx-auto max-w-[36rem] text-[13.5px]" style={{ color: "var(--ink-3)" }}>
        Value comes from successful aai-cli and gog write actions, and activity comes from messages and webhook
        invocations. Figures appear here once your agents do either.
      </p>
    </div>
  );
}
