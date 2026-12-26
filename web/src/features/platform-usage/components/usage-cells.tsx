import { AlertTriangle, ArrowDownRight, ArrowUpRight, CircleSlash } from "lucide-react";

import { Badge } from "@/components/badge";
import { formatSpend } from "@/features/costs/format";
import { formatRelativeTime } from "@/shared/date";

import type { UsageOrganization } from "../schemas";
import { LOW_CREDIT_SHARE } from "../utils-overview";

/** Change from the window before: an arrow and a percentage, "new" when nothing was spent before. */
export function ChangeLabel({ current, previous }: { current: number; previous: number }) {
  if (previous === 0) {
    return current > 0 ? <span style={{ color: "var(--ink-4)" }}>new</span> : null;
  }
  const change = (current - previous) / previous;
  const percent = Math.round(Math.abs(change) * 100);
  if (percent === 0) return <span style={{ color: "var(--ink-4)" }}>no change</span>;
  const Icon = change > 0 ? ArrowUpRight : ArrowDownRight;
  return (
    <span
      className="inline-flex items-center gap-0.5"
      style={{ color: "var(--ink-3)" }}
      title={`${formatSpend(previous)} in the window before`}
    >
      <Icon size={12} aria-hidden />
      <span className="sr-only">{change > 0 ? "up" : "down"}</span>
      {percent}%
    </span>
  );
}

/** Spend in the period: the amount, its change (none when `previous` is null), and a bar
 *  of its share of the largest shown. */
export function SpendCell({
  spend,
  previous,
  largest,
  align = "end",
}: {
  spend: number;
  previous: number | null;
  largest: number;
  align?: "start" | "end";
}) {
  const share = largest > 0 ? Math.min(1, spend / largest) : 0;
  return (
    <div className={`flex min-w-[8.5rem] flex-col gap-1 ${align === "end" ? "items-end" : "items-start"}`}>
      <div className={`flex items-baseline gap-2 ${align === "start" ? "flex-row-reverse" : ""}`}>
        <span className="text-[12px] tabular-nums">
          {previous !== null && <ChangeLabel current={spend} previous={previous} />}
        </span>
        <span className="font-semibold tabular-nums" style={{ color: "var(--ink)" }}>
          {formatSpend(spend)}
        </span>
      </div>
      <div className="h-[3px] w-full overflow-hidden rounded-full" style={{ background: "var(--line)" }} aria-hidden>
        <div className="h-full rounded-full" style={{ width: `${share * 100}%`, background: "var(--accent-color)" }} />
      </div>
    </div>
  );
}

type BalanceState = "out" | "low" | "ok";

export function balanceState(row: UsageOrganization): BalanceState | null {
  if (!row.onCredit || row.balanceUsd === null) return null;
  if (row.balanceUsd <= 0) return "out";
  if (row.creditGrantedUsd && row.balanceUsd / row.creditGrantedUsd <= LOW_CREDIT_SHARE) return "low";
  return "ok";
}

/** The balance, with a meter of what is left of the credit granted, and a status when low or out. */
export function BalanceCell({ row }: { row: UsageOrganization }) {
  if (!row.exists) return <span style={{ color: "var(--ink-5)" }}>—</span>;
  if (!row.onCredit) return <span style={{ color: "var(--ink-4)" }}>Renewing limit</span>;
  if (row.balanceUsd === null) return <span style={{ color: "var(--ink-4)" }}>Not observed yet</span>;
  const state = balanceState(row);
  const left = row.creditGrantedUsd ? Math.max(0, Math.min(1, row.balanceUsd / row.creditGrantedUsd)) : 0;
  const tone = state === "out" ? "var(--err)" : state === "low" ? "var(--warn)" : "var(--ink-4)";
  return (
    <div className="flex min-w-[7.5rem] flex-col items-end gap-1">
      <div className="flex items-center gap-1.5">
        {state === "out" && (
          <Badge variant="danger">
            <CircleSlash size={11} aria-hidden /> Out
          </Badge>
        )}
        {state === "low" && (
          <Badge variant="warn">
            <AlertTriangle size={11} aria-hidden /> Low
          </Badge>
        )}
        <span
          className="font-medium tabular-nums"
          style={{ color: state === "out" ? "var(--err)" : "var(--ink)" }}
          title={row.creditGrantedUsd !== null ? `${formatSpend(row.creditGrantedUsd)} granted` : undefined}
        >
          {formatSpend(row.balanceUsd)}
        </span>
      </div>
      <div className="h-[3px] w-full overflow-hidden rounded-full" style={{ background: "var(--line)" }} aria-hidden>
        <div className="h-full rounded-full" style={{ width: `${left * 100}%`, background: tone }} />
      </div>
    </div>
  );
}

/** Trial, deleted, and how the Organization pays. */
export function OrganizationBadges({ row }: { row: UsageOrganization }) {
  return (
    <>
      {!row.exists && <Badge>Deleted</Badge>}
      {row.isTrial && <Badge variant="accent">Trial</Badge>}
      {row.exists && row.onCredit && <Badge>On credit</Badge>}
    </>
  );
}

export function LastActivity({ at }: { at: string | null }) {
  if (!at) return <span style={{ color: "var(--ink-5)" }}>Never</span>;
  return (
    <time dateTime={at} title={new Date(at).toLocaleString()} style={{ color: "var(--ink-3)" }}>
      {formatRelativeTime(at)}
    </time>
  );
}
