import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from "recharts";

import {
  type ChartConfig,
  ChartContainer,
  ChartLegend,
  ChartLegendContent,
  ChartTooltip,
  ChartTooltipContent,
} from "@/components/ui/chart";
import { EmptyChart } from "@/features/costs/components/spend-over-time-chart";
import { formatMonth, formatMonthShort, formatSpend } from "@/features/costs/format";

import type { MonthlyUsage } from "../schemas";

// Categorical slots in a fixed order, checked with the dataviz palette validator for
// adjacent pairs (stacked segments): every hard gate passes on the white card. Four
// sit below 3:1 against white, so the chart carries a legend, a tooltip and a table.
// Colour follows rank in the response, which the server orders by spend.
const ORGANIZATION_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"];
// Neutral, so the named series stay the ones the eye goes to. Validated in stack order
// with the slots above: Other is dark enough to part from the pink beneath it for every
// colour vision, and from Unattributed above it.
const OTHER_COLOR = "#78716c";
const UNATTRIBUTED_COLOR = "#a8a29e";

// Whole dollars, three significant digits: "$1.35K", never "$1.4k" for 1,350 or cents.
const axisMoney = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  notation: "compact",
  maximumSignificantDigits: 3,
});

function colorFor(key: string, index: number) {
  if (key === "other") return OTHER_COLOR;
  if (key === "unattributed") return UNATTRIBUTED_COLOR;
  return ORGANIZATION_COLORS[index] ?? OTHER_COLOR;
}

/** Spend per month for the last 12 months, stacked by the Organizations that spent most. */
export function MonthlySpendChart({
  monthly,
  title = "Spend per month",
  description = "The last 12 months by UTC calendar month, the five organizations that spent most named. This month is to date.",
}: {
  monthly: MonthlyUsage;
  title?: string;
  description?: string;
}) {
  const [showTable, setShowTable] = useState(false);
  const { rows, config, keys } = useMemo(() => {
    // Chart keys become CSS variable names, so an id is prefixed to a safe name.
    const safe = monthly.series.map((series, index) => ({ ...series, chartKey: `s${index}` }));
    const chartConfig: ChartConfig = {};
    safe.forEach((series, index) => {
      chartConfig[series.chartKey] = { label: series.label, color: colorFor(series.key, index) };
    });
    const data = monthly.months.map((month, position) => {
      const row: Record<string, string | number> = { month, total: monthly.totals[position] ?? 0 };
      for (const series of safe) row[series.chartKey] = series.spend[position] ?? 0;
      return row;
    });
    return { rows: data, config: chartConfig, keys: safe.map((series) => series.chartKey) };
  }, [monthly]);

  const lastMonth = monthly.months.at(-1);
  const hasSpend = monthly.totals.some((total) => total > 0);

  return (
    <section className="af-card mb-6 p-4" aria-labelledby="usage-monthly-heading">
      <div className="mb-2 flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h2 id="usage-monthly-heading" className="m-0 text-[14px] font-semibold" style={{ color: "var(--ink)" }}>
            {title}
          </h2>
          <p className="m-0 mt-0.5 text-[12px]" style={{ color: "var(--ink-3)" }}>
            {description}
          </p>
        </div>
        {hasSpend && (
          <button
            type="button"
            className="af-btn flex-shrink-0"
            aria-pressed={showTable}
            onClick={() => setShowTable((shown) => !shown)}
          >
            {showTable ? "Show chart" : "Show table"}
          </button>
        )}
      </div>

      {!hasSpend ? (
        <EmptyChart>No spend in the last 12 months.</EmptyChart>
      ) : showTable ? (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[13px]" data-testid="usage-monthly-table">
            <thead>
              <tr style={{ color: "var(--ink-3)" }}>
                <th scope="col" className="px-2 py-2 text-left font-medium">
                  Month
                </th>
                {monthly.series.map((series) => (
                  <th key={series.key} scope="col" className="whitespace-nowrap px-2 py-2 text-right font-medium">
                    {series.label}
                  </th>
                ))}
                <th scope="col" className="px-2 py-2 text-right font-medium">
                  Total
                </th>
              </tr>
            </thead>
            <tbody>
              {monthly.months.map((month, position) => (
                <tr key={month} style={{ borderTop: "1px solid var(--line)" }}>
                  <td className="whitespace-nowrap px-2 py-2">
                    {formatMonth(month)}
                    {month === lastMonth ? " (to date)" : ""}
                  </td>
                  {monthly.series.map((series) => (
                    <td key={series.key} className="px-2 py-2 text-right tabular-nums">
                      {formatSpend(series.spend[position] ?? 0)}
                    </td>
                  ))}
                  <td className="px-2 py-2 text-right font-medium tabular-nums">
                    {formatSpend(monthly.totals[position] ?? 0)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <ChartContainer
          config={config}
          className="h-[280px] w-full"
          data-testid="usage-monthly-chart"
          role="img"
          aria-label={`${title}, the last 12 months, stacked by ${monthly.series.map((series) => series.label).join(", ")}. Use Show table for the figures.`}
        >
          {/* The table is the accessible view; the chart is not a keyboard stop of its own. */}
          <BarChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }} accessibilityLayer={false}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} />
            <XAxis
              dataKey="month"
              tickFormatter={(value: string) => formatMonthShort(value)}
              tickLine={false}
              axisLine={false}
              // Every month where there is room; on a phone recharts drops some, never overlaps them.
              interval="preserveStartEnd"
              minTickGap={8}
              tick={{ fontSize: 11 }}
            />
            <YAxis
              tickLine={false}
              axisLine={false}
              width={64}
              tickFormatter={(value: number) => axisMoney.format(value)}
              tick={{ fontSize: 11 }}
            />
            <ChartTooltip
              cursor={{ fill: "var(--line)", opacity: 0.4 }}
              // Top of the stack first, the way the bar reads.
              itemSorter={(item) => -keys.indexOf(String(item.dataKey))}
              content={
                <ChartTooltipContent
                  labelFormatter={(_, payload) => {
                    const month = String(payload?.[0]?.payload?.month ?? "");
                    const total = Number(payload?.[0]?.payload?.total ?? 0);
                    return `${formatMonth(month)}${month === lastMonth ? " (to date)" : ""} · ${formatSpend(total)}`;
                  }}
                  formatter={(value, name, item) => (
                    <>
                      <div className="h-2.5 w-2.5 shrink-0 rounded-[2px]" style={{ backgroundColor: item?.color }} />
                      <div className="flex flex-1 items-center justify-between gap-3 leading-none">
                        <span className="text-muted-foreground">{config[String(name)]?.label ?? String(name)}</span>
                        <span className="font-mono font-medium text-foreground tabular-nums">
                          {formatSpend(Number(value))}
                        </span>
                      </div>
                    </>
                  )}
                />
              }
            />
            <ChartLegend content={<ChartLegendContent />} verticalAlign="top" />
            {keys.map((key, index) => (
              <Bar
                key={key}
                dataKey={key}
                stackId="spend"
                fill={`var(--color-${key})`}
                // A thin card-coloured edge keeps neighbouring segments apart.
                stroke="var(--card)"
                strokeWidth={2}
                radius={index === keys.length - 1 ? [4, 4, 0, 0] : 0}
                isAnimationActive={false}
                maxBarSize={44}
              />
            ))}
          </BarChart>
        </ChartContainer>
      )}
    </section>
  );
}
