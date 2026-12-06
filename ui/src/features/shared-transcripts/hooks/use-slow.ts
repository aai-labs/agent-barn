"use client";

import { useEffect, useState } from "react";

/** How long a wait lasts before the UI says it is taking longer than usual. */
export const SLOW_AFTER_MS = 5000;

/** True once `active` has stayed true for `after` milliseconds; false again as soon as it ends. */
export function useSlow(active: boolean, after = SLOW_AFTER_MS): boolean {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!active) return;
    const timer = setTimeout(() => setSlow(true), after);
    return () => {
      clearTimeout(timer);
      setSlow(false);
    };
  }, [active, after]);
  return active && slow;
}
