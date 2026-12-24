declare global {
  interface Window {
    __earlyRefresh?: Promise<unknown>;
    __earlyReads?: Record<string, Promise<unknown>>;
  }
}

/** Early reads answer the page's first requests only: later, the same address is asked again. */
const EARLY_READ_WINDOW_MS = 15_000;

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

/**
 * The body of a GET index.html already sent for this exact address, once and only during
 * the page's first seconds. Null when there is none or it did not succeed: the caller
 * then sends the request itself, so an early read never produces an error.
 */
export async function takeEarlyRead(url: string): Promise<unknown> {
  if (typeof window === "undefined") return null;
  const early = window.__earlyReads?.[url];
  if (!early) return null;
  delete window.__earlyReads?.[url];
  if (performance.now() > EARLY_READ_WINDOW_MS) return null;
  return early;
}
