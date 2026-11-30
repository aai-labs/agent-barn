"use client";

import { AlertTriangle } from "lucide-react";

/**
 * Said wherever storage sizes are set while the platform's storage doesn't hold Agents to
 * them (a deploy setting, false for local-path), so nobody takes a size for a limit.
 */
export function StorageNotEnforcedNotice({ className = "" }: { className?: string }) {
  return (
    <div
      role="note"
      data-testid="storage-not-enforced-notice"
      className={`flex items-start gap-2 rounded-lg px-3 py-2.5 text-[13px] leading-relaxed ${className}`}
      style={{ background: "var(--warn-soft)", color: "var(--ink-2)" }}
    >
      <AlertTriangle width={15} height={15} className="mt-[2px] flex-shrink-0" style={{ color: "var(--warn)" }} />
      <span>
        This platform&apos;s storage doesn&apos;t hold agents to these sizes. An agent can store more than its size, and
        giving it a larger size may not take effect until the platform moves to storage that does.
      </span>
    </div>
  );
}
