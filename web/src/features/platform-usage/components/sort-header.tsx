import type { CSSProperties } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";

import type { SortDirection } from "../utils";

/** A sortable column heading, as the cost tables have them. */
export function SortHeader({
  label,
  numeric,
  active,
  direction,
  onSort,
  style,
  rowSpan,
}: {
  label: string;
  numeric: boolean;
  active: boolean;
  direction: SortDirection;
  onSort: () => void;
  style?: CSSProperties;
  rowSpan?: number;
}) {
  return (
    <th
      scope="col"
      rowSpan={rowSpan}
      className={`whitespace-nowrap px-2 pb-1.5 font-medium ${numeric ? "text-right" : "text-left"} ${rowSpan ? "pt-2.5 align-bottom" : ""}`}
      style={{ borderBottom: "1px solid var(--line)", ...style }}
      aria-sort={active ? (direction === "asc" ? "ascending" : "descending") : "none"}
    >
      <button
        type="button"
        className={`af-hover-bg inline-flex items-center gap-1 rounded px-1.5 py-1 ${numeric ? "flex-row-reverse" : ""}`}
        style={{ color: active ? "var(--ink)" : "var(--ink-3)" }}
        onClick={onSort}
      >
        {label}
        {active && (direction === "asc" ? <ChevronUp size={13} aria-hidden /> : <ChevronDown size={13} aria-hidden />)}
      </button>
    </th>
  );
}

export function useSortToggle<K extends string>(
  sortKey: K,
  setSortKey: (key: K) => void,
  setDirection: (update: (direction: SortDirection) => SortDirection) => void,
  textKeys: readonly K[],
) {
  return (key: K) => {
    if (key === sortKey) {
      setDirection((direction) => (direction === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(key);
    // Names read best A–Z; figures, biggest first.
    setDirection(() => (textKeys.includes(key) ? "asc" : "desc"));
  };
}
