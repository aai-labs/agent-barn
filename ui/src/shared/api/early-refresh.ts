declare global {
  interface Window {
    __earlyRefresh?: Promise<unknown>;
  }
}

/**
 * The refresh index.html started before the app's code loaded, once. Null when there was
 * none or it did not succeed: the caller then refreshes itself, and that request decides
 * whether the session has ended.
 */
export async function takeEarlyRefresh(): Promise<unknown> {
  if (typeof window === "undefined" || !window.__earlyRefresh) return null;
  const early = window.__earlyRefresh;
  delete window.__earlyRefresh;
  return early;
}
