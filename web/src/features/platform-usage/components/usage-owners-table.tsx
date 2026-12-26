import { type ReactNode, useMemo, useState } from "react";

import { Badge } from "@/components/badge";
import { formatSpend } from "@/features/costs/format";
import { Link } from "@/shared/link";

import type { UsageOwnerRow } from "../schemas";
import { downloadCsv, filterOwners, type OwnerFilters, ownersCsv, sortRows, type SortDirection, sum } from "../utils";
import { SortHeader, useSortToggle } from "./sort-header";
import { SpendCell } from "./usage-cells";
import { UsageTableToolbar } from "./usage-table-toolbar";

type SortKey = "user" | "organizations" | "periodSpend" | "totalSpend";
const TEXT_KEYS = ["user"] as const;
// Owned Organizations named in a row before the rest are counted.
const ORGANIZATIONS_NAMED = 3;

function valueFor(row: UsageOwnerRow, key: SortKey): string | number {
  switch (key) {
    case "user":
      return (row.fullName || row.email).toLowerCase();
    case "organizations":
      return row.organizations.length;
    case "periodSpend":
      return row.periodSpend;
    case "totalSpend":
      return row.totalSpend;
  }
}

function UserName({ row }: { row: UsageOwnerRow }) {
  return (
    <div className="min-w-0">
      <div className="truncate font-medium" style={{ color: "var(--ink)" }}>
        {row.fullName || row.email}
      </div>
      {row.fullName && (
        <div className="truncate text-[12px]" style={{ color: "var(--ink-3)" }}>
          {row.email}
        </div>
      )}
    </div>
  );
}

function OwnedOrganizations({ row }: { row: UsageOwnerRow }) {
  const [expanded, setExpanded] = useState(false);
  const named = expanded ? row.organizations : row.organizations.slice(0, ORGANIZATIONS_NAMED);
  const rest = row.organizations.length - named.length;
  return (
    <div className="flex flex-wrap items-center gap-1">
      {named.map((organization) => (
        <Link
          key={organization.organizationId}
          to="/dashboard/platform/usage/organizations/$organizationId"
          params={{ organizationId: organization.organizationId }}
          className="rounded-full hover:underline"
        >
          <Badge>{organization.organizationName}</Badge>
        </Link>
      ))}
      {/* The button stays where it is, so focus stays on it whichever way it turns. */}
      {row.organizations.length > ORGANIZATIONS_NAMED && (
        <button
          type="button"
          className="rounded-full text-[11.5px] font-medium hover:underline"
          style={{ color: "var(--ink-2)" }}
          aria-expanded={expanded}
          onClick={() => setExpanded((shown) => !shown)}
        >
          {expanded ? "Show fewer" : `+${rest} more`}
        </button>
      )}
    </div>
  );
}

/**
 * Each user who owns an Organization, with what those Organizations spent. It is not
 * the person's own spend: calls are counted per Organization and Agent, never per person.
 */
export function UsageOwnersTable({
  owners,
  filters,
  onFiltersChange,
  period,
  isRefreshing,
}: {
  owners: UsageOwnerRow[];
  filters: OwnerFilters;
  onFiltersChange: (change: Partial<OwnerFilters>) => void;
  period: ReactNode;
  isRefreshing: boolean;
}) {
  const [sortKey, setSortKey] = useState<SortKey>("periodSpend");
  const [direction, setDirection] = useState<SortDirection>("desc");
  const toggle = useSortToggle(sortKey, setSortKey, setDirection, TEXT_KEYS);
  const shown = useMemo(
    () => sortRows(filterOwners(owners, filters), (row) => valueFor(row, sortKey), direction),
    [owners, filters, sortKey, direction],
  );
  const largest = Math.max(0, ...shown.map((row) => row.periodSpend));
  const filtered = shown.length !== owners.length;
  const num = "px-3 py-2.5 text-right tabular-nums";

  return (
    <>
      <UsageTableToolbar
        id="usage-owners"
        period={period}
        query={filters.query}
        onQueryChange={(query) => onFiltersChange({ query })}
        searchLabel="Search users or organizations"
        spentOnly={filters.spentOnly}
        onSpentOnlyChange={(spentOnly) => onFiltersChange({ spentOnly })}
        shown={shown.length}
        total={owners.length}
        noun="users"
        isRefreshing={isRefreshing}
        onExport={() => downloadCsv("platform-usage-owners.csv", ownersCsv(shown))}
      />

      {shown.length === 0 ? (
        <div className="af-card px-4 py-12 text-center text-[13px]" style={{ color: "var(--ink-3)" }}>
          {owners.length === 0 ? "No organization has an owner." : "No user matches these filters."}
        </div>
      ) : (
        <>
          <div className="af-card hidden overflow-x-auto lg:block">
            <table className="w-full border-collapse text-[13px]" data-testid="usage-owners-table">
              <thead style={{ background: "var(--bg-soft)" }}>
                <tr>
                  {(
                    [
                      ["user", "User", false],
                      ["organizations", "Organizations owned", false],
                      ["periodSpend", "Spend in period", true],
                      ["totalSpend", "Spend to date", true],
                    ] as const
                  ).map(([key, label, numeric]) => (
                    <SortHeader
                      key={key}
                      label={label}
                      numeric={numeric}
                      active={key === sortKey}
                      direction={direction}
                      onSort={() => toggle(key)}
                      style={{ paddingTop: "0.5rem" }}
                    />
                  ))}
                </tr>
              </thead>
              <tbody>
                {shown.map((row) => (
                  <tr key={row.userId} className="af-hover-bg" style={{ borderTop: "1px solid var(--line)" }}>
                    <td className="max-w-[18rem] px-3 py-2.5">
                      <UserName row={row} />
                    </td>
                    <td className="px-3 py-2.5">
                      <OwnedOrganizations row={row} />
                    </td>
                    <td className={num}>
                      <div className="ml-auto max-w-[12rem]">
                        <SpendCell spend={row.periodSpend} previous={row.previousPeriodSpend} largest={largest} />
                      </div>
                    </td>
                    <td className={num}>{formatSpend(row.totalSpend)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="font-semibold" style={{ borderTop: "2px solid var(--line)", color: "var(--ink)" }}>
                  <td className="px-3 py-2.5" colSpan={2}>
                    Total{filtered ? ` of ${shown.length} shown` : ""}
                  </td>
                  <td className={num}>{formatSpend(sum(shown, (row) => row.periodSpend))}</td>
                  <td className={num}>{formatSpend(sum(shown, (row) => row.totalSpend))}</td>
                </tr>
              </tfoot>
            </table>
          </div>

          <ol className="m-0 flex list-none flex-col gap-2.5 p-0 lg:hidden" data-testid="usage-owners-cards">
            {shown.map((row) => (
              <li key={row.userId} className="af-card p-4">
                <UserName row={row} />
                <div className="mt-2">
                  <OwnedOrganizations row={row} />
                </div>
                <div className="mt-3 flex items-end justify-between gap-4 text-[13px]">
                  <div className="flex-1">
                    <SpendCell
                      spend={row.periodSpend}
                      previous={row.previousPeriodSpend}
                      largest={largest}
                      align="start"
                    />
                  </div>
                  <span className="text-[12px] whitespace-nowrap" style={{ color: "var(--ink-3)" }}>
                    {formatSpend(row.totalSpend)} to date
                  </span>
                </div>
              </li>
            ))}
            <li
              className="af-card flex justify-between p-4 text-[13px] tabular-nums"
              data-testid="usage-owners-total-card"
            >
              <span className="font-semibold" style={{ color: "var(--ink)" }}>
                Total{filtered ? ` of ${shown.length} shown` : ""}
              </span>
              <span>
                <span className="font-semibold" style={{ color: "var(--ink)" }}>
                  {formatSpend(sum(shown, (row) => row.periodSpend))}
                </span>{" "}
                <span style={{ color: "var(--ink-3)" }}>in period</span>
              </span>
            </li>
          </ol>
        </>
      )}
    </>
  );
}
