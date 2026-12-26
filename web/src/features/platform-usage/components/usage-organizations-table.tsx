import { useMemo, useState } from "react";
import { Download } from "lucide-react";

import { formatSpend } from "@/features/costs/format";

import type { UsageOrganization } from "../schemas";
import { downloadCsv, organizationsCsv, sortRows, type SortDirection } from "../utils";
import { SortHeader, useSortToggle } from "./sort-header";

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

/** Every Organization, sortable by any column and exportable as CSV. */
export function UsageOrganizationsTable({ organizations }: { organizations: UsageOrganization[] }) {
  const [sortKey, setSortKey] = useState<SortKey>("periodSpend");
  const [direction, setDirection] = useState<SortDirection>("desc");
  const toggle = useSortToggle(sortKey, setSortKey, setDirection, TEXT_KEYS);
  const sorted = useMemo(
    () => sortRows(organizations, (row) => valueFor(row, sortKey), direction),
    [organizations, sortKey, direction],
  );

  return (
    <section className="af-card mb-6 p-4" aria-labelledby="usage-organizations-heading">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2
            id="usage-organizations-heading"
            className="m-0 text-[14px] font-semibold"
            style={{ color: "var(--ink)" }}
          >
            Organizations
          </h2>
          <p className="m-0 mt-0.5 text-[12px]" style={{ color: "var(--ink-4)" }}>
            Credit bought, amount paid and balance are to date; spend and calls cover the period. Amount paid is what
            credit purchases were paid, less refunds and disputes; subscription payments are not included.
          </p>
        </div>
        <button
          type="button"
          className="af-btn"
          disabled={organizations.length === 0}
          onClick={() => downloadCsv("platform-usage-organizations.csv", organizationsCsv(sorted))}
        >
          <Download size={14} aria-hidden /> Export CSV
        </button>
      </div>

      {organizations.length === 0 ? (
        <p className="m-0 text-[13px]" style={{ color: "var(--ink-3)" }}>
          No organizations yet.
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
              {sorted.map((row) => (
                <tr key={row.organizationId} style={{ borderTop: "1px solid var(--line)" }}>
                  <td className="px-2 py-2" style={{ color: "var(--ink)" }}>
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
                        <div>{row.owner.fullName || row.owner.email}</div>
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
                  <td className="px-2 py-2 text-right tabular-nums" style={{ color: "var(--ink)" }}>
                    {formatSpend(row.periodSpend)}
                  </td>
                  <td className="px-2 py-2 text-right tabular-nums">{formatSpend(row.totalSpend)}</td>
                  <td className="px-2 py-2 text-right tabular-nums">{formatSpend(row.creditPurchasedUsd)}</td>
                  <td className="px-2 py-2 text-right tabular-nums">{formatSpend(row.amountPaidUsd)}</td>
                  <td
                    className="px-2 py-2 text-right tabular-nums"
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
                  <td className="px-2 py-2 text-right tabular-nums" style={{ color: "var(--ink-3)" }}>
                    {row.periodCalls.toLocaleString()}
                  </td>
                  <td className="whitespace-nowrap px-2 py-2 text-right" style={{ color: "var(--ink-3)" }}>
                    {formatDay(row.lastActivityAt)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
