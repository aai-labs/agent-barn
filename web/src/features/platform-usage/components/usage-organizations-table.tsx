import { useMemo, useState } from "react";
import { Download } from "lucide-react";

import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { formatSpend } from "@/features/costs/format";

import type { UsageOrganization } from "../schemas";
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
import { SortHeader, useSortToggle } from "./sort-header";
import { UsageTableToolbar } from "./usage-table-toolbar";

type SortKey =
  | "organization"
  | "owner"
  | "periodSpend"
  | "totalSpend"
  | "creditPurchased"
  | "amountPaid"
  | "balance"
  | "calls"
  | "lastActivity";

const COLUMNS: { key: SortKey; label: string; numeric: boolean }[] = [
  { key: "organization", label: "Organization", numeric: false },
  { key: "owner", label: "Owner", numeric: false },
  { key: "periodSpend", label: "Spend in period", numeric: true },
  { key: "totalSpend", label: "Total spend", numeric: true },
  { key: "creditPurchased", label: "Credit bought", numeric: true },
  { key: "amountPaid", label: "Amount paid", numeric: true },
  { key: "balance", label: "Balance", numeric: true },
  { key: "calls", label: "Calls", numeric: true },
  { key: "lastActivity", label: "Last activity", numeric: true },
];
const TEXT_KEYS = ["organization", "owner"] as const;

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
    case "owner":
      return row.owner?.email.toLowerCase() ?? null;
    case "periodSpend":
      return row.periodSpend;
    case "totalSpend":
      return row.totalSpend;
    case "creditPurchased":
      return row.creditPurchasedUsd;
    case "amountPaid":
      return row.amountPaidUsd;
    case "balance":
      return row.balanceUsd;
    case "calls":
      return row.periodCalls;
    case "lastActivity":
      return row.lastActivityAt;
  }
}

function formatDay(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

const cell = "px-2 py-2 text-right tabular-nums";

/** Every Organization, searchable, filterable, sortable by any column and exportable as CSV. */
export function UsageOrganizationsTable({
  organizations,
  filters,
  onFiltersChange,
}: {
  organizations: UsageOrganization[];
  filters: OrganizationFilters;
  onFiltersChange: (change: Partial<OrganizationFilters>) => void;
}) {
  const [sortKey, setSortKey] = useState<SortKey>("periodSpend");
  const [direction, setDirection] = useState<SortDirection>("desc");
  const toggle = useSortToggle(sortKey, setSortKey, setDirection, TEXT_KEYS);
  const shown = useMemo(
    () => sortRows(filterOrganizations(organizations, filters), (row) => valueFor(row, sortKey), direction),
    [organizations, filters, sortKey, direction],
  );

  return (
    <section className="af-card mb-6 p-4" aria-labelledby="usage-organizations-heading">
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h2
            id="usage-organizations-heading"
            className="m-0 text-[14px] font-semibold"
            style={{ color: "var(--ink)" }}
          >
            Organizations
          </h2>
          <p className="m-0 mt-0.5 text-[12px]" style={{ color: "var(--ink-4)" }}>
            Spend and calls cover the period; credit, amount paid and balance are to date. Amount paid excludes
            subscriptions.
          </p>
        </div>
        <button
          type="button"
          className="af-btn flex-shrink-0"
          disabled={shown.length === 0}
          onClick={() => downloadCsv("platform-usage-organizations.csv", organizationsCsv(shown))}
        >
          <Download size={14} aria-hidden /> Export CSV
        </button>
      </div>

      <UsageTableToolbar
        id="usage-organizations"
        query={filters.query}
        onQueryChange={(query) => onFiltersChange({ query })}
        searchLabel="Search organizations or owners"
        spentOnly={filters.spentOnly}
        onSpentOnlyChange={(spentOnly) => onFiltersChange({ spentOnly })}
        shown={shown.length}
        total={organizations.length}
        noun="organizations"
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
        <p className="m-0 py-6 text-center text-[13px]" style={{ color: "var(--ink-3)" }}>
          {organizations.length === 0 ? "No organizations yet." : "No organization matches these filters."}
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[13px]" data-testid="usage-organizations-table">
            <thead>
              <tr>
                {COLUMNS.map(({ key, label, numeric }) => (
                  <SortHeader
                    key={key}
                    label={label}
                    numeric={numeric}
                    active={key === sortKey}
                    direction={direction}
                    onSort={() => toggle(key)}
                  />
                ))}
              </tr>
            </thead>
            <tbody>
              {shown.map((row) => (
                <tr key={row.organizationId} style={{ borderTop: "1px solid var(--line)" }}>
                  <td className="px-2 py-2 whitespace-nowrap" style={{ color: "var(--ink)" }}>
                    <span className="font-medium">{row.organizationName}</span>
                    {!row.exists && (
                      <span className="ml-2 text-[12px]" style={{ color: "var(--ink-4)" }}>
                        deleted
                      </span>
                    )}
                    {row.isTrial && (
                      <span className="ml-2 text-[12px]" style={{ color: "var(--ink-4)" }}>
                        trial
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2" style={{ color: "var(--ink-2)" }}>
                    {row.owner ? (
                      <>
                        <div className="whitespace-nowrap">{row.owner.fullName || row.owner.email}</div>
                        {row.owner.fullName && (
                          <div className="text-[12px]" style={{ color: "var(--ink-4)" }}>
                            {row.owner.email}
                          </div>
                        )}
                      </>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className={cell} style={{ color: "var(--ink)" }}>
                    {formatSpend(row.periodSpend)}
                  </td>
                  <td className={cell}>{formatSpend(row.totalSpend)}</td>
                  <td className={cell}>{formatSpend(row.creditPurchasedUsd)}</td>
                  <td className={cell}>{formatSpend(row.amountPaidUsd)}</td>
                  <td
                    className={cell}
                    style={{ color: row.balanceUsd !== null && row.balanceUsd < 0 ? "var(--err)" : undefined }}
                    title={
                      row.balanceUsd !== null
                        ? undefined
                        : row.onCredit
                          ? "Spend not observed yet"
                          : "On a renewing spend limit, not credit"
                    }
                  >
                    {row.balanceUsd === null ? "—" : formatSpend(row.balanceUsd)}
                  </td>
                  <td className={cell} style={{ color: "var(--ink-3)" }}>
                    {row.periodCalls.toLocaleString()}
                  </td>
                  <td className="whitespace-nowrap px-2 py-2 text-right" style={{ color: "var(--ink-3)" }}>
                    {formatDay(row.lastActivityAt)}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="font-semibold" style={{ borderTop: "2px solid var(--line)", color: "var(--ink)" }}>
                <td className="px-2 py-2" colSpan={2}>
                  Total, {shown.length} {shown.length === 1 ? "organization" : "organizations"}
                </td>
                <td className={cell}>{formatSpend(sum(shown, (row) => row.periodSpend))}</td>
                <td className={cell}>{formatSpend(sum(shown, (row) => row.totalSpend))}</td>
                <td className={cell}>{formatSpend(sum(shown, (row) => row.creditPurchasedUsd))}</td>
                <td className={cell}>{formatSpend(sum(shown, (row) => row.amountPaidUsd))}</td>
                <td className={cell}>{formatSpend(sum(shown, (row) => row.balanceUsd))}</td>
                <td className={cell}>{sum(shown, (row) => row.periodCalls).toLocaleString()}</td>
                <td />
              </tr>
            </tfoot>
          </table>
        </div>
      )}
    </section>
  );
}
