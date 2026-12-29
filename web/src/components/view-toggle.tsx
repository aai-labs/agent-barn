import type { LucideIcon } from "lucide-react";

export type ViewOption<View extends string> = { view: View; label: string; icon: LucideIcon };

/** Switches a page between ways of showing the same things, such as a board and a list. */
export function ViewToggle<View extends string>({
  views,
  value,
  onChange,
}: {
  views: ViewOption<View>[];
  value: View;
  onChange: (view: View) => void;
}) {
  return (
    <div
      role="group"
      aria-label="View"
      className="inline-flex rounded-lg border p-0.5"
      style={{ borderColor: "var(--line)" }}
    >
      {views.map(({ view, label, icon: Icon }) => (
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
