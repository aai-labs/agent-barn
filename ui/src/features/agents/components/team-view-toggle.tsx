"use client";

import { LayoutGrid, List } from "lucide-react";

import type { TeamView } from "./team-filters";

const VIEWS: { view: TeamView; label: string; icon: typeof List }[] = [
  { view: "grid", label: "Grid", icon: LayoutGrid },
  { view: "list", label: "List", icon: List },
];

/** Switches the Team page between its cards and its list; mirrors the Task pages' toggle. */
export function TeamViewToggle({ value, onChange }: { value: TeamView; onChange: (view: TeamView) => void }) {
  return (
    <div role="group" aria-label="View" className="inline-flex rounded-lg border p-0.5" style={{ borderColor: "var(--line)" }}>
      {VIEWS.map(({ view, label, icon: Icon }) => (
        <button
          key={view}
          type="button"
          aria-pressed={value === view}
          className="flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[0.82rem] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent-color)]"
          style={value === view ? { background: "var(--bg-soft)", color: "var(--ink)" } : { color: "var(--ink-3)" }}
          onClick={() => onChange(view)}
        >
          <Icon size={14} aria-hidden /> {label}
        </button>
      ))}
    </div>
  );
}
