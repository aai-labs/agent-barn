import { AlertTriangle, RefreshCw } from "lucide-react";

/**
 * Said above figures that are still on screen after a refresh failed.
 *
 * A failed refresh keeps the last answer rather than replacing the page with an error,
 * so opened rows stay open; this says the figures are not current, and from when.
 */
export function RefreshFailedNotice({
  updatedAt,
  onRetry,
  isRetrying,
}: {
  updatedAt: number;
  onRetry: () => void;
  isRetrying: boolean;
}) {
  const time = formatUpdatedAt(updatedAt);

  return (
    <div
      className="af-card mb-4 flex flex-wrap items-center justify-between gap-3 px-4 py-3"
      role="status"
      data-testid="refresh-failed-notice"
    >
      <div className="flex min-w-0 items-center gap-3">
        <AlertTriangle size={16} className="flex-shrink-0" style={{ color: "var(--ink-4)" }} />
        <p className="m-0 text-[13px]" style={{ color: "var(--ink-2)" }}>
          Couldn&apos;t refresh. These figures are from {time}.
        </p>
      </div>
      <button
        type="button"
        className="af-btn af-btn-sm flex-shrink-0"
        onClick={onRetry}
        disabled={isRetrying}
      >
        <RefreshCw size={14} /> Retry
      </button>
    </div>
  );
}

/** A time today; with the date when older, as polling stops while the tab is hidden. */
function formatUpdatedAt(updatedAt: number) {
  const at = new Date(updatedAt);
  const time = at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (at.toDateString() === new Date().toDateString()) return time;
  return `${at.toLocaleDateString([], { month: "short", day: "numeric" })}, ${time}`;
}
