import type { UsageOrganization } from "./schemas";

/** An Organization on credit is low when what is left is at most this share of what it was granted, or none. */
export const LOW_CREDIT_SHARE = 0.2;

/** Organizations on credit with little or nothing left, lowest balance first. */
export function lowCreditOrganizations(rows: UsageOrganization[], limit = 10): UsageOrganization[] {
  return rows
    .filter(
      (row) =>
        row.onCredit &&
        row.balanceUsd !== null &&
        (row.balanceUsd <= 0 ||
          (row.creditGrantedUsd !== null &&
            row.creditGrantedUsd > 0 &&
            row.balanceUsd / row.creditGrantedUsd <= LOW_CREDIT_SHARE)),
    )
    .sort((a, b) => (a.balanceUsd ?? 0) - (b.balanceUsd ?? 0))
    .slice(0, limit);
}

/** The Organizations that spent most in the period. */
export function topSpenders(rows: UsageOrganization[], limit = 10): UsageOrganization[] {
  return rows
    .filter((row) => row.periodSpend > 0)
    .sort((a, b) => b.periodSpend - a.periodSpend)
    .slice(0, limit);
}
