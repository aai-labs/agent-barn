import { getRouteApi } from "@tanstack/react-router";
import { useCallback, useMemo, useState } from "react";
import { RefreshCw } from "lucide-react";

import { scrollPageToTop } from "@/features/navigation/page-scroll";

import { useEventDeliveryEventTypes } from "../hooks/use-event-delivery-event-types";
import { useEventDeliverySummary } from "../hooks/use-event-delivery-summary";
import { useEventDeliveries } from "../hooks/use-event-deliveries";
import type { EventDeliveryStatus } from "../schemas";
import { type EventDeliveryFilters } from "../utils";
import { EventDeliveryFilterBar } from "./event-delivery-filter-bar";
import { EventDeliveryList } from "./event-delivery-list";
import { EventDeliverySummaryCards } from "./event-delivery-summary-cards";

const routeApi = getRouteApi("/_app/dashboard/platform/event-deliveries");

export function EventDeliveryMonitorPage() {
  const search = routeApi.useSearch();
  const navigate = routeApi.useNavigate();
  const setUrlFilters = useCallback(
    (patch: Partial<typeof search>) => void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true }),
    [navigate],
  );
  const urlFilters = useMemo(
    () => ({
      ...search,
      q: search.q ?? "",
      orgId: search.orgId ?? "",
      orgName: search.orgName ?? "",
      from: search.from ?? "",
      to: search.to ?? "",
    }),
    [search],
  );
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const filters: EventDeliveryFilters = useMemo(
    () => ({
      search: urlFilters.q || undefined,
      status: urlFilters.status,
      organizationId: urlFilters.orgId || undefined,
      eventName: urlFilters.eventName,
      createdFrom: urlFilters.from || undefined,
      createdTo: urlFilters.to || undefined,
      sort: urlFilters.sort,
    }),
    [urlFilters],
  );

  const hasActiveFilters = !!(
    filters.search ||
    filters.status ||
    filters.organizationId ||
    filters.eventName ||
    filters.createdFrom ||
    filters.createdTo
  );

  const summary = useEventDeliverySummary();
  const { eventTypes } = useEventDeliveryEventTypes();
  const {
    deliveries,
    total,
    isLoading,
    isFetchingNextPage,
    isFetchingNextPageError,
    hasNextPage,
    fetchNextPage,
    error,
    refetch,
  } = useEventDeliveries(filters);

  const handleChange = useCallback(
    (key: keyof typeof urlFilters, value: string | null) => {
      setUrlFilters({ [key]: value || undefined });
    },
    [setUrlFilters],
  );

  const handleClear = useCallback(() => {
    setUrlFilters({
      q: undefined,
      status: undefined,
      orgId: undefined,
      orgName: undefined,
      eventName: undefined,
      from: undefined,
      to: undefined,
    });
  }, [setUrlFilters]);

  const handleOrganizationChange = useCallback(
    (organization: { id: string; name: string } | null) => {
      setUrlFilters({
        orgId: organization?.id,
        orgName: organization?.name,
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

  const handleSelectStatus = useCallback(
    (status: EventDeliveryStatus) => {
      setUrlFilters({ status: urlFilters.status === status ? undefined : status });
    },
    [setUrlFilters, urlFilters.status],
  );

  const handleRefresh = useCallback(() => {
    setExpandedId(null);
    void summary.refetch();
    void refetch();
    scrollPageToTop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [summary.refetch, refetch]);

  return (
    <div>
      <div className="flex flex-wrap items-start justify-between gap-3 mb-7">
        <div>
          <h1 className="text-[28px] font-semibold tracking-tight m-0 mb-1" style={{ color: "var(--ink)" }}>
            Event Delivery Monitor
          </h1>
          <p className="text-[14px] m-0" style={{ color: "var(--ink-3)" }}>
            Inspect delivery pipeline health and diagnose handler failures.
          </p>
        </div>
        <button className="af-btn flex-shrink-0" onClick={handleRefresh}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      <EventDeliverySummaryCards
        summary={summary.summary}
        isLoading={summary.isLoading}
        activeStatus={filters.status}
        onSelectStatus={handleSelectStatus}
      />

      <EventDeliveryFilterBar
        values={urlFilters}
        onChange={handleChange}
        onOrganizationChange={handleOrganizationChange}
        onDateRangeChange={handleDateRangeChange}
        eventTypes={eventTypes}
        hasActiveFilters={hasActiveFilters}
        onClear={handleClear}
      />

      <p className="text-[13px] mb-3" style={{ color: "var(--ink-4)" }}>
        {total.toLocaleString()} {total === 1 ? "delivery" : "deliveries"}
      </p>

      <EventDeliveryList
        deliveries={deliveries}
        isLoading={isLoading}
        error={isFetchingNextPageError ? undefined : error}
        onRetry={() => void refetch()}
        expandedId={expandedId}
        onToggleExpand={(id) => setExpandedId((current) => (current === id ? null : id))}
        hasActiveFilters={hasActiveFilters}
        hasNextPage={hasNextPage}
        fetchNextPage={() => void fetchNextPage()}
        isFetchingNextPage={isFetchingNextPage}
        isFetchingNextPageError={isFetchingNextPageError}
      />

      {isFetchingNextPageError && (
        <p className="py-4 text-center text-[13px]" style={{ color: "var(--err)" }}>
          Unable to load more deliveries.{" "}
          <button type="button" className="underline" onClick={() => void fetchNextPage()}>
            Try again
          </button>
        </p>
      )}
    </div>
  );
}
