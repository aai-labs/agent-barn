import { Loader2 } from "lucide-react";

import { DateRangePicker } from "@/components/date-range-picker";
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

import { USAGE_PERIODS, type UsagePeriod } from "../schemas";

const PERIOD_LABEL: Record<UsagePeriod, string> = {
  month: "This month",
  "30d": "Last 30 days",
  custom: "Custom dates",
};

type PeriodProps = {
  period: UsagePeriod;
  from: string | undefined;
  to: string | undefined;
  onPeriodChange: (period: UsagePeriod) => void;
  onRangeChange: (from: string, to: string) => void;
};

/** The period a Usage page reads: this month, the last 30 days, or picked dates. Placed
 *  in a toolbar of the caller's. */
export function UsagePeriodControls({ period, from, to, onPeriodChange, onRangeChange }: PeriodProps) {
  return (
    <>
      <Select value={period} onValueChange={(value) => onPeriodChange(value as UsagePeriod)}>
        <SelectTrigger className="af-input !h-auto" style={{ width: "10rem" }} aria-label="Period">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            {USAGE_PERIODS.map((option) => (
              <SelectItem key={option} value={option}>
                {PERIOD_LABEL[option]}
              </SelectItem>
            ))}
          </SelectGroup>
        </SelectContent>
      </Select>
      {period === "custom" && !from && (
        <span className="text-[12.5px]" style={{ color: "var(--ink-3)" }}>
          Showing the last 30 days until dates are picked.
        </span>
      )}
      {period === "custom" && (
        <DateRangePicker
          from={from ?? ""}
          to={to ?? ""}
          onChange={onRangeChange}
          placeholder="Pick dates"
          width="16rem"
          ariaLabel="Date range"
        />
      )}
    </>
  );
}

/** The period controls on a row of their own. */
export function UsagePeriodFilter({
  period,
  from,
  to,
  onPeriodChange,
  onRangeChange,
  isRefreshing,
}: {
  period: UsagePeriod;
  from: string | undefined;
  to: string | undefined;
  onPeriodChange: (period: UsagePeriod) => void;
  onRangeChange: (from: string, to: string) => void;
  isRefreshing: boolean;
}) {
  return (
    <div className="mb-5 flex flex-wrap items-center gap-2.5">
      <UsagePeriodControls
        period={period}
        from={from}
        to={to}
        onPeriodChange={onPeriodChange}
        onRangeChange={onRangeChange}
      />
      {isRefreshing && <Loader2 size={15} className="animate-spin" aria-label="Refreshing" />}
    </div>
  );
}

/** Names the window a figure is compared against, e.g. "the 26 days before". */
export function previousWindowLabel(fromDate: string, toDate: string): string {
  const span = new Date(toDate).getTime() - new Date(fromDate).getTime();
  if (span < 86_400_000) {
    const hours = Math.max(1, Math.round(span / 3_600_000));
    return `the ${hours} ${hours === 1 ? "hour" : "hours"} before`;
  }
  const days = Math.round(span / 86_400_000);
  return `the ${days} ${days === 1 ? "day" : "days"} before`;
}
