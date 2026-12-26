import { useCallback, useEffect, useRef, type ReactNode } from "react";

import { Checkbox } from "@/components/ui/checkbox";
import { SearchInput } from "@/components/search-input";

/** The search, filters and count above a usage table. */
export function UsageTableToolbar({
  id,
  query,
  onQueryChange,
  searchLabel,
  spentOnly,
  onSpentOnlyChange,
  shown,
  total,
  noun,
  children,
}: {
  id: string;
  query: string;
  onQueryChange: (query: string) => void;
  searchLabel: string;
  spentOnly: boolean;
  onSpentOnlyChange: (spentOnly: boolean) => void;
  shown: number;
  total: number;
  noun: string;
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
    <div className="mb-3 flex flex-wrap items-center gap-2.5">
      <SearchInput
        initialValue={query}
        onSearch={reportQuery}
        placeholder={searchLabel}
        ariaLabel={searchLabel}
        className="w-full sm:w-72"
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
      <span className="text-[12.5px] sm:ml-auto" style={{ color: "var(--ink-4)" }}>
        {shown === total ? `${total} ${noun}` : `${shown} of ${total} ${noun}`}
      </span>
    </div>
  );
}
