import { useCallback, useEffect, useRef, type ReactNode } from "react";
import { Download, Loader2 } from "lucide-react";

import { Checkbox } from "@/components/ui/checkbox";
import { SearchInput } from "@/components/search-input";

/** One row above a usage table: the period, search, filters, the count and export. */
export function UsageTableToolbar({
  id,
  period,
  query,
  onQueryChange,
  searchLabel,
  spentOnly,
  onSpentOnlyChange,
  shown,
  total,
  noun,
  onExport,
  isRefreshing,
  children,
}: {
  id: string;
  period: ReactNode;
  query: string;
  onQueryChange: (query: string) => void;
  searchLabel: string;
  spentOnly: boolean;
  onSpentOnlyChange: (spentOnly: boolean) => void;
  shown: number;
  total: number;
  noun: string;
  onExport: () => void;
  isRefreshing: boolean;
  children?: ReactNode;
}) {
  // SearchInput reports again whenever its callback changes, so hand it one that never
  // does and reaches the latest handler through a ref.
  const latest = useRef(onQueryChange);
  useEffect(() => {
    latest.current = onQueryChange;
  }, [onQueryChange]);
  const queryRef = useRef(query);
  useEffect(() => {
    queryRef.current = query;
  }, [query]);
  const reportQuery = useCallback((value: string) => {
    if (value !== queryRef.current) latest.current(value);
  }, []);

  return (
    <div className="mb-4 flex flex-wrap items-center gap-2.5">
      {period}
      <SearchInput
        initialValue={query}
        onSearch={reportQuery}
        placeholder={searchLabel}
        ariaLabel={searchLabel}
        className="w-full sm:w-64"
      />
      {children}
      <label htmlFor={`${id}-spent`} className="flex items-center gap-2 text-[13px]" style={{ color: "var(--ink-2)" }}>
        <Checkbox
          id={`${id}-spent`}
          checked={spentOnly}
          onCheckedChange={(checked) => onSpentOnlyChange(checked === true)}
        />
        Spent in period only
      </label>
      <div className="ml-auto flex items-center gap-3">
        {isRefreshing && <Loader2 size={15} className="animate-spin" aria-label="Refreshing" />}
        <span className="text-[12.5px]" style={{ color: "var(--ink-3)" }} role="status">
          {shown === total ? `${total} ${noun}` : `${shown} of ${total} ${noun}`}
        </span>
        <button type="button" className="af-btn" disabled={shown === 0} onClick={onExport}>
          <Download size={14} aria-hidden /> Export CSV
        </button>
      </div>
    </div>
  );
}
