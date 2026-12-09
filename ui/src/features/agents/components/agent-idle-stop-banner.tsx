"use client";

import { formatDistanceToNow } from "date-fns";
import { PowerOff } from "lucide-react";

import { useAgentIdleAutostop } from "../hooks/use-agent-idle-autostop";
import type { Agent } from "../schemas";

// The daily check could stop it by the next time anyone looks, so warn this far ahead.
const WARN_WITHIN_MS = 2 * 86_400_000;

function formatDays(days: number) {
  return days === 1 ? "1 day" : `${days} days`;
}

/** When an Agent idle autostop stops at `stopsAfter` will be stopped, said for a warning; null
 *  while that is too far off to warn about. */
export function idleStopWarning(stopsAfter: string, now = Date.now()): string | null {
  const stopsAt = new Date(stopsAfter).getTime();
  if (stopsAt - now > WARN_WITHIN_MS) return null;
  return stopsAt <= now ? "at the next daily check" : formatDistanceToNow(stopsAt, { addSuffix: true });
}

/** Warns, on every section of the Agent page, that idle autostop is about to stop the Agent. */
export function AgentIdleStopBanner({ agent }: { agent: Agent }) {
  const forecast = useAgentIdleAutostop(agent);
  const when = forecast?.stopsAfter ? idleStopWarning(forecast.stopsAfter) : null;
  if (!forecast || !when) return null;

  return (
    <div
      data-testid="agent-idle-stop-banner"
      role="status"
      className="mb-6 flex items-center gap-3 rounded-2xl px-4 py-3.5"
      style={{
        background: "var(--warn-soft)",
        border: "1px solid color-mix(in srgb, var(--warn) 25%, transparent)",
      }}
    >
      <span
        className="grid h-8 w-8 flex-shrink-0 place-items-center rounded-lg"
        style={{ background: "color-mix(in srgb, var(--warn) 14%, transparent)", color: "var(--warn)" }}
      >
        <PowerOff size={16} />
      </span>
      <p className="m-0 text-[0.844rem] leading-relaxed" style={{ color: "var(--warn)" }}>
        Nobody has used {agent.name} lately. Running Agents unused for {formatDays(forecast.idleDays)} are stopped,
        so it will be stopped {when}. A message to it keeps it running.
      </p>
    </div>
  );
}
