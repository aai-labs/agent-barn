import { type ReactNode, useMemo, useState } from "react";

import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { formatSpend } from "@/features/costs/format";
import { Link } from "@/shared/link";

import type { PlatformUsage, UsageOrganization } from "../schemas";
import {
  BILLING_FILTERS,
  type BillingFilter,
  downloadCsv,
  filterOrganizations,
  type OrganizationFilters,
  organizationsCsv,
  sortRows,
  type SortDirection,
  sum,
} from "../utils";
import { BalanceCell, LastActivity, OrganizationBadges, SpendCell } from "./usage-cells";
import { SortHeader, useSortToggle } from "./sort-header";
import { UsageTableToolbar } from "./usage-table-toolbar";

type SortKey = "organization" | "periodSpend" | "calls" | "totalSpend" | "bought" | "paid" | "balance" | "lastActivity";
const TEXT_KEYS = ["organization"] as const;

// Columns under the group they belong to, so which figures cover the period and which
// are to date is read from the header rather than a sentence.
const GROUPS: { label: string; columns: { key: SortKey; label: string }[] }[] = [
  {
    label: "In period",
    columns: [
      { key: "periodSpend", label: "Spend" },
      { key: "calls", label: "Calls" },
    ],
  },
  { label: "To date", columns: [{ key: "totalSpend", label: "Spend" }] },
  {
    label: "Credit",
    columns: [
      { key: "bought", label: "Bought" },
      { key: "paid", label: "Paid" },
      { key: "balance", label: "Balance" },
    ],
  },
];

const BILLING_LABEL: Record<BillingFilter | "all", string> = {
  all: "All billing",
  credit: "On credit",
  renewing: "Renewing limit",
  trial: "Trials",
};

function valueFor(row: UsageOrganization, key: SortKey): string | number | null {
  switch (key) {
    case "organization":
      return row.organizationName.toLowerCase();
    case "periodSpend":
      return row.periodSpend;
    case "calls":
      return row.periodCalls;
    case "totalSpend":
      return row.totalSpend;
    case "bought":
      return row.creditPurchasedUsd;
    case "paid":
      return row.amountPaidUsd;
    case "balance":
      return row.balanceUsd;
    case "lastActivity":
      return row.lastActivityAt;
  }
}

const num = "px-3 py-2.5 text-right tabular-nums";
const groupStart = { borderLeft: "1px solid var(--line)" };

function OrganizationName({ row }: { row: UsageOrganization }) {
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center gap-1.5">
        <Link
          to="/dashboard/platform/usage/organizations/$organizationId"
          params={{ organizationId: row.organizationId }}
          className="font-medium break-words hover:underline lg:whitespace-nowrap"
          style={{ color: row.exists ? "var(--ink)" : "var(--ink-3)" }}
        >
          {row.organizationName}
        </Link>
        <OrganizationBadges row={row} />
      </div>
      <div className="mt-0.5 truncate text-[12px]" style={{ color: "var(--ink-3)" }}>
        {row.owner ? (row.owner.fullName ? `${row.owner.fullName} · ${row.owner.email}` : row.owner.email) : "No owner"}
      </div>
    </div>
  );
}

/** Every Organization: searchable, filterable, sortable, and exportable as CSV. */
export function UsageOrganizationsTable({
  usage,
  filters,
  onFiltersChange,
  period,
  isRefreshing,
}: {
  usage: PlatformUsage;
  filters: OrganizationFilters;
  onFiltersChange: (change: Partial<OrganizationFilters>) => void;
  period: ReactNode;
  isRefreshing: boolean;
}) {
  const { organizations, unattributed } = usage;
  const [sortKey, setSortKey] = useState<SortKey>("periodSpend");
  const [direction, setDirection] = useState<SortDirection>("desc");
  const toggle = useSortToggle(sortKey, setSortKey, setDirection, TEXT_KEYS);
  const shown = useMemo(
    () => sortRows(filterOrganizations(organizations, filters), (row) => valueFor(row, sortKey), direction),
    [organizations, filters, sortKey, direction],
  );
  const largest = Math.max(0, ...shown.map((row) => row.periodSpend));
  const filtered = shown.length !== organizations.length || filters.query !== "";
  // Unattributed spend belongs to no row; it is listed with every Organization, so the
  // total adds up to the platform's, and left out of a filtered list, which it isn't part of.
  const showUnattributed = !filtered && (unattributed.periodSpend > 0 || unattributed.totalSpend > 0);
  const total = (value: (row: UsageOrganization) => number | null) => sum(shown, value);

  const header = (key: SortKey, label: string, first = false) => (
    <SortHeader
      key={key}
      label={label}
      numeric
      active={key === sortKey}
      direction={direction}
      onSort={() => toggle(key)}
      style={first ? groupStart : undefined}
    />
  );

  return (
    <>
      <UsageTableToolbar
        id="usage-organizations"
        period={period}
        query={filters.query}
        onQueryChange={(query) => onFiltersChange({ query })}
        searchLabel="Search organizations or owners"
        spentOnly={filters.spentOnly}
        onSpentOnlyChange={(spentOnly) => onFiltersChange({ spentOnly })}
        shown={shown.length}
        total={organizations.length}
        noun="organizations"
        isRefreshing={isRefreshing}
        onExport={() => downloadCsv("platform-usage-organizations.csv", organizationsCsv(shown))}
      >
        <Select
          value={filters.billing ?? "all"}
          onValueChange={(value) =>
            onFiltersChange({ billing: value === "all" ? undefined : (value as BillingFilter) })
          }
        >
          <SelectTrigger className="af-input !h-auto" style={{ width: "10.5rem" }} aria-label="Billing">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectGroup>
              {(["all", ...BILLING_FILTERS] as const).map((option) => (
                <SelectItem key={option} value={option}>
                  {BILLING_LABEL[option]}
                </SelectItem>
              ))}
            </SelectGroup>
          </SelectContent>
        </Select>
      </UsageTableToolbar>

      {shown.length === 0 ? (
        <div className="af-card px-4 py-12 text-center text-[13px]" style={{ color: "var(--ink-3)" }}>
          {organizations.length === 0 ? "No organizations yet." : "No organization matches these filters."}
        </div>
      ) : (
        <>
          <div className="af-card hidden overflow-x-auto lg:block">
            <table className="w-full border-collapse text-[13px]" data-testid="usage-organizations-table">
              <thead style={{ background: "var(--bg-soft)" }}>
                <tr>
                  <SortHeader
                    label="Organization"
                    numeric={false}
                    rowSpan={2}
                    active={sortKey === "organization"}
                    direction={direction}
                    onSort={() => toggle("organization")}
                  />
                  {GROUPS.map((group) => (
                    <th
                      key={group.label}
                      scope="colgroup"
                      colSpan={group.columns.length}
                      className="px-3 pt-2.5 text-center text-[11px] font-medium tracking-wide uppercase"
                      style={{ ...groupStart, color: "var(--ink-3)" }}
                    >
                      <span className="block pb-1" style={{ borderBottom: "1px solid var(--line)" }}>
                        {group.label}
                      </span>
                    </th>
                  ))}
                  <SortHeader
                    label="Last activity"
                    numeric
                    rowSpan={2}
                    active={sortKey === "lastActivity"}
                    direction={direction}
                    onSort={() => toggle("lastActivity")}
                    style={groupStart}
                  />
                </tr>
                <tr>
                  {GROUPS.flatMap((group) =>
                    group.columns.map((column, index) => header(column.key, column.label, index === 0)),
                  )}
                </tr>
              </thead>
              <tbody>
                {shown.map((row) => (
                  <tr key={row.organizationId} className="af-hover-bg" style={{ borderTop: "1px solid var(--line)" }}>
                    <td className="max-w-[22rem] px-3 py-2.5">
                      <OrganizationName row={row} />
                    </td>
                    <td className={num} style={groupStart}>
                      <SpendCell
                        spend={row.periodSpend}
                        previous={row.exists ? row.previousPeriodSpend : null}
                        largest={largest}
                      />
                    </td>
                    <td className={num} style={{ color: "var(--ink-3)" }}>
                      {row.periodCalls.toLocaleString()}
                    </td>
                    <td className={num} style={groupStart}>
                      {formatSpend(row.totalSpend)}
                    </td>
                    <td className={num} style={groupStart}>
                      {row.creditPurchasedUsd ? formatSpend(row.creditPurchasedUsd) : <Muted />}
                    </td>
                    <td className={num}>{row.amountPaidUsd ? formatSpend(row.amountPaidUsd) : <Muted />}</td>
                    <td className={num}>
                      <BalanceCell row={row} />
                    </td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap" style={groupStart}>
                      <LastActivity at={row.lastActivityAt} />
                    </td>
                  </tr>
                ))}
                {showUnattributed && (
                  <tr
                    style={{ borderTop: "1px solid var(--line)", color: "var(--ink-3)" }}
                    data-testid="usage-unattributed"
                  >
                    <td className="px-3 py-2.5">
                      <div className="font-medium">Unattributed</div>
                      <div className="text-[12px]" style={{ color: "var(--ink-3)" }}>
                        Spend no organization could be named for
                      </div>
                    </td>
                    <td className={num} style={groupStart}>
                      {formatSpend(unattributed.periodSpend)}
                    </td>
                    <td className={num}>{unattributed.periodCalls.toLocaleString()}</td>
                    <td className={num} style={groupStart}>
                      {formatSpend(unattributed.totalSpend)}
                    </td>
                    <td colSpan={3} style={groupStart} />
                    <td style={groupStart} />
                  </tr>
                )}
              </tbody>
              <tfoot>
                <tr
                  className="font-semibold"
                  style={{ borderTop: "2px solid var(--line-strong, var(--line))", color: "var(--ink)" }}
                >
                  <td className="px-3 py-2.5">Total{filtered ? ` of ${shown.length} shown` : ""}</td>
                  <td className={num} style={groupStart}>
                    {formatSpend(total((row) => row.periodSpend) + (showUnattributed ? unattributed.periodSpend : 0))}
                  </td>
                  <td className={num}>
                    {(
                      total((row) => row.periodCalls) + (showUnattributed ? unattributed.periodCalls : 0)
                    ).toLocaleString()}
                  </td>
                  <td className={num} style={groupStart}>
                    {formatSpend(total((row) => row.totalSpend) + (showUnattributed ? unattributed.totalSpend : 0))}
                  </td>
                  <td className={num} style={groupStart}>
                    {formatSpend(total((row) => row.creditPurchasedUsd))}
                  </td>
                  <td className={num}>{formatSpend(total((row) => row.amountPaidUsd))}</td>
                  <td className={num}>{formatSpend(total((row) => row.balanceUsd))}</td>
                  <td style={groupStart} />
                </tr>
              </tfoot>
            </table>
          </div>

          <ol className="m-0 flex list-none flex-col gap-2.5 p-0 lg:hidden" data-testid="usage-organizations-cards">
            {shown.map((row) => (
              <li key={row.organizationId} className="af-card p-4">
                <OrganizationName row={row} />
                <div className="mt-3 grid grid-cols-2 gap-3 text-[13px]">
                  <div>
                    <div className="text-[11px] uppercase" style={{ color: "var(--ink-3)" }}>
                      Spend in period
                    </div>
                    <SpendCell
                      spend={row.periodSpend}
                      previous={row.exists ? row.previousPeriodSpend : null}
                      largest={largest}
                      align="start"
                    />
                  </div>
                  <div>
                    <div className="text-right text-[11px] uppercase" style={{ color: "var(--ink-3)" }}>
                      Balance
                    </div>
                    <div className="flex justify-end">
                      <BalanceCell row={row} />
                    </div>
                  </div>
                </div>
                <div className="mt-2 flex justify-between text-[12px]" style={{ color: "var(--ink-3)" }}>
                  <span>{formatSpend(row.totalSpend)} to date</span>
                  <LastActivity at={row.lastActivityAt} />
                </div>
              </li>
            ))}
            {showUnattributed && (
              <li className="af-card p-4" style={{ color: "var(--ink-3)" }} data-testid="usage-unattributed-card">
                <div className="font-medium">Unattributed</div>
                <div className="text-[12px]">Spend no organization could be named for</div>
                <div className="mt-2 flex justify-between text-[13px] tabular-nums">
                  <span>{formatSpend(unattributed.periodSpend)} in period</span>
                  <span>{formatSpend(unattributed.totalSpend)} to date</span>
                </div>
              </li>
            )}
            <li className="af-card p-4" data-testid="usage-organizations-total-card">
              <div className="font-semibold" style={{ color: "var(--ink)" }}>
                Total{filtered ? ` of ${shown.length} shown` : ""}
              </div>
              <div className="mt-2 grid grid-cols-2 gap-y-1 text-[13px] tabular-nums" style={{ color: "var(--ink-2)" }}>
                <span>In period</span>
                <span className="text-right font-semibold" style={{ color: "var(--ink)" }}>
                  {formatSpend(total((row) => row.periodSpend) + (showUnattributed ? unattributed.periodSpend : 0))}
                </span>
                <span>To date</span>
                <span className="text-right">
                  {formatSpend(total((row) => row.totalSpend) + (showUnattributed ? unattributed.totalSpend : 0))}
                </span>
                <span>Balance</span>
                <span className="text-right">{formatSpend(total((row) => row.balanceUsd))}</span>
              </div>
            </li>
          </ol>
        </>
      )}
    </>
  );
}

function Muted() {
  return <span style={{ color: "var(--ink-5)" }}>—</span>;
}
