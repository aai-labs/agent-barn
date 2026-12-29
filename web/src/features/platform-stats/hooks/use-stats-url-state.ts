import { getRouteApi } from "@tanstack/react-router";
import { useCallback, useEffect, useMemo, useState } from "react";

import type { AgentPlatform, MessageDirection } from "../schemas";

const DEFAULT_WINDOW_DAYS = 30;

export interface StatsUrlState {
  from: string;
  to: string;
  organizationId: string | null;
  platform: AgentPlatform | null;
  direction: MessageDirection;
}

function startOfDayIso(date: Date): string {
  const start = new Date(date);
  start.setHours(0, 0, 0, 0);
  return start.toISOString();
}

function endOfDayIso(date: Date): string {
  const end = new Date(date);
  end.setHours(23, 59, 59, 999);
  return end.toISOString();
}

/** Local-day bounds covering today and the previous `DEFAULT_WINDOW_DAYS - 1` days. */
export function defaultWindow(at: Date = new Date()): { from: string; to: string } {
  const start = new Date(at);
  start.setDate(start.getDate() - (DEFAULT_WINDOW_DAYS - 1));
  return { from: startOfDayIso(start), to: endOfDayIso(at) };
}

function readInstant(raw: string | undefined): string | null {
  if (!raw) return null;
  return Number.isNaN(new Date(raw).getTime()) ? null : raw;
}

const routeApi = getRouteApi("/_app/dashboard/platform/");

/**
 * The panel's window and filters, kept in the Platform overview's address. With no window in
 * the address the panel shows the default one and writes it there, so a copied link
 * reproduces what was on screen.
 */
export function useStatsUrlState() {
  const search = routeApi.useSearch();
  const navigate = routeApi.useNavigate();
  // Fixed for the page's life: a default recomputed each render would never settle.
  const [fallback] = useState(() => defaultWindow());

  const from = readInstant(search.from) ?? fallback.from;
  const to = readInstant(search.to) ?? fallback.to;
  const state: StatsUrlState = useMemo(
    () => ({
      from,
      to,
      organizationId: search.org ?? null,
      platform: search.app ?? null,
      direction: search.direction,
    }),
    [from, to, search.org, search.app, search.direction],
  );

  const write = useCallback(
    (next: Partial<StatsUrlState>) =>
      void navigate({
        search: (prev) => ({
          ...prev,
          ...("from" in next && { from: next.from }),
          ...("to" in next && { to: next.to }),
          ...("organizationId" in next && { org: next.organizationId ?? undefined }),
          ...("platform" in next && { app: next.platform ?? undefined }),
          ...("direction" in next && { direction: next.direction }),
        }),
        replace: true,
        resetScroll: false,
      }),
    [navigate],
  );

  useEffect(() => {
    if (search.from !== from || search.to !== to) write({ from, to });
  }, [search.from, search.to, from, to, write]);

  return { state, write };
}
