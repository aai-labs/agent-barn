import type { UsageOrganization, UsageOwnerRow, UsagePeriod } from "./schemas";

/** The query string the API reads for a period: a preset, or explicit UTC bounds. */
export function usageWindowParams(period: UsagePeriod, from: string | undefined, to: string | undefined, now: Date) {
  const params = new URLSearchParams();
  if (period === "month") {
    // The calendar month in UTC, the way the server groups months.
    params.set("from_date", new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1)).toISOString());
  } else if (period === "custom" && from) {
    params.set("from_date", from);
    if (to) params.set("to_date", to);
  } else {
    params.set("period", "THIRTY_DAYS");
  }
  return params;
}

function csvCell(value: string | number | null): string {
  if (value === null) return "";
  const text = String(value);
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/** Rows as CSV, one line each, the header first. */
export function toCsv(header: string[], rows: (string | number | null)[][]): string {
  return [header, ...rows].map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

const money = (value: number | null) => (value === null ? null : value.toFixed(2));

export function organizationsCsv(organizations: UsageOrganization[]): string {
  return toCsv(
    [
      "Organization",
      "Organization ID",
      "Owner email",
      "Owner name",
      "Spend in period (USD)",
      "Calls in period",
      "Total spend (USD)",
      "Credit bought (USD)",
      "Amount paid (USD)",
      "Balance (USD)",
      "Last activity",
      "Deleted",
    ],
    organizations.map((row) => [
      row.organizationName,
      row.organizationId,
      row.owner?.email ?? null,
      row.owner?.fullName ?? null,
      money(row.periodSpend),
      row.periodCalls,
      money(row.totalSpend),
      money(row.creditPurchasedUsd),
      money(row.amountPaidUsd),
      money(row.balanceUsd),
      row.lastActivityAt,
      row.exists ? "no" : "yes",
    ]),
  );
}

export function ownersCsv(owners: UsageOwnerRow[]): string {
  return toCsv(
    [
      "Owner email",
      "Owner name",
      "Organizations owned",
      "Spend of owned organizations in period (USD)",
      "Total spend of owned organizations (USD)",
    ],
    owners.map((row) => [
      row.email,
      row.fullName,
      row.organizations.map((organization) => organization.organizationName).join("; "),
      money(row.periodSpend),
      money(row.totalSpend),
    ]),
  );
}

/** Hands the browser a CSV file to save. */
export function downloadCsv(filename: string, csv: string) {
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export type SortDirection = "asc" | "desc";

/** A copy of `rows` ordered by `value`, names A–Z and figures biggest first by default;
 *  a missing figure always sorts last. */
export function sortRows<T>(rows: T[], value: (row: T) => string | number | null, direction: SortDirection): T[] {
  return [...rows].sort((a, b) => {
    const left = value(a);
    const right = value(b);
    if (left === right) return 0;
    if (left === null) return 1;
    if (right === null) return -1;
    const order = left < right ? -1 : 1;
    return direction === "asc" ? order : -order;
  });
}

/** How an Organization pays for model spend, as the Organizations filter offers it. */
export const BILLING_FILTERS = ["credit", "renewing", "trial"] as const;
export type BillingFilter = (typeof BILLING_FILTERS)[number];

export type OrganizationFilters = { query: string; billing: BillingFilter | undefined; spentOnly: boolean };
export type OwnerFilters = { query: string; spentOnly: boolean };

const matches = (query: string, ...values: (string | null | undefined)[]) => {
  const needle = query.trim().toLowerCase();
  return !needle || values.some((value) => value?.toLowerCase().includes(needle));
};

/** Organizations matching a search (name, owner name or email, id), a billing kind and,
 *  optionally, only those that spent in the period. */
export function filterOrganizations(rows: UsageOrganization[], filters: OrganizationFilters): UsageOrganization[] {
  return rows.filter(
    (row) =>
      matches(filters.query, row.organizationName, row.organizationId, row.owner?.email, row.owner?.fullName) &&
      (filters.billing === undefined ||
        (filters.billing === "credit" && row.onCredit) ||
        (filters.billing === "renewing" && row.exists && !row.onCredit) ||
        (filters.billing === "trial" && row.isTrial)) &&
      (!filters.spentOnly || row.periodSpend > 0),
  );
}

/** Owners matching a search (name, email, an owned Organization's name) and, optionally,
 *  only those whose Organizations spent in the period. */
export function filterOwners(rows: UsageOwnerRow[], filters: OwnerFilters): UsageOwnerRow[] {
  return rows.filter(
    (row) =>
      matches(
        filters.query,
        row.email,
        row.fullName,
        ...row.organizations.map((organization) => organization.organizationName),
      ) &&
      (!filters.spentOnly || row.periodSpend > 0),
  );
}

export const sum = <T>(rows: T[], value: (row: T) => number | null) =>
  rows.reduce((total, row) => total + (value(row) ?? 0), 0);
