import { useMemo, useState } from "react";
import { Download } from "lucide-react";

import { formatSpend } from "@/features/costs/format";

import type { UsageOwnerRow } from "../schemas";
import { downloadCsv, ownersCsv, sortRows, type SortDirection } from "../utils";
import { SortHeader, useSortToggle } from "./sort-header";

type SortKey = "user" | "organizations" | "periodSpend" | "totalSpend";

const COLUMNS: { key: SortKey; label: string; numeric: boolean }[] = [
  { key: "user", label: "User", numeric: false },
  { key: "organizations", label: "Organizations owned", numeric: false },
  { key: "periodSpend", label: "Spend in period", numeric: true },
  { key: "totalSpend", label: "Total spend", numeric: true },
];
const TEXT_KEYS = ["user", "organizations"] as const;

function valueFor(row: UsageOwnerRow, key: SortKey): string | number {
  switch (key) {
    case "user":
      return row.email.toLowerCase();
    case "organizations":
      return row.organizations.length;
    case "periodSpend":
      return row.periodSpend;
    case "totalSpend":
      return row.totalSpend;
  }
}

/**
 * Each user who owns an Organization, with what those Organizations spent. It is not
 * the person's own spend: calls are counted per Organization and Agent, never per person.
 */
export function UsageOwnersTable({ owners }: { owners: UsageOwnerRow[] }) {
  const [sortKey, setSortKey] = useState<SortKey>("periodSpend");
  const [direction, setDirection] = useState<SortDirection>("desc");
  const toggle = useSortToggle(sortKey, setSortKey, setDirection, TEXT_KEYS);
  const sorted = useMemo(
    () => sortRows(owners, (row) => valueFor(row, sortKey), direction),
    [owners, sortKey, direction],
  );

  return (
    <section className="af-card mb-6 p-4" aria-labelledby="usage-owners-heading">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="usage-owners-heading" className="m-0 text-[14px] font-semibold" style={{ color: "var(--ink)" }}>
            Users: spend of owned organizations
          </h2>
          <p className="m-0 mt-0.5 text-[12px]" style={{ color: "var(--ink-4)" }}>
            What the organizations each user owns spent. Not the user&apos;s own spend: Agent Barn records spend per
            organization and agent, not per person.
          </p>
        </div>
        <button
          type="button"
          className="af-btn"
          disabled={owners.length === 0}
          onClick={() => downloadCsv("platform-usage-owners.csv", ownersCsv(sorted))}
        >
          <Download size={14} aria-hidden /> Export CSV
        </button>
      </div>

      {owners.length === 0 ? (
        <p className="m-0 text-[13px]" style={{ color: "var(--ink-3)" }}>
          No organization has an owner.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[13px]" data-testid="usage-owners-table">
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
                <tr key={row.userId} style={{ borderTop: "1px solid var(--line)" }}>
                  <td className="px-2 py-2" style={{ color: "var(--ink)" }}>
                    <div className="font-medium">{row.fullName || row.email}</div>
                    {row.fullName && (
                      <div className="text-[12px]" style={{ color: "var(--ink-4)" }}>
                        {row.email}
                      </div>
                    )}
                  </td>
                  <td className="px-2 py-2" style={{ color: "var(--ink-2)" }}>
                    {row.organizations.map((organization) => organization.organizationName).join(", ")}
                  </td>
                  <td className="px-2 py-2 text-right tabular-nums" style={{ color: "var(--ink)" }}>
                    {formatSpend(row.periodSpend)}
                  </td>
                  <td className="px-2 py-2 text-right tabular-nums">{formatSpend(row.totalSpend)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
