const MAX_RETURN_PATH_LENGTH = 2048;

/** A path on this web app to return to after logging in, or null for anything that could leave it. */
export function safeReturnPath(path: unknown): string | null {
  if (
    typeof path !== "string" ||
    !path ||
    path.length > MAX_RETURN_PATH_LENGTH ||
    !path.startsWith("/") ||
    path.startsWith("//") ||
    path.includes("\\") ||
    Array.from(path).some((character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127)
  ) {
    return null;
  }
  return path;
}

/** A query parameter's first value: one given more than once arrives as a list. */
export function firstValue(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

export function loginPathReturningTo(path: string): string {
  const returnPath = safeReturnPath(path);
  return returnPath ? `/login?next=${encodeURIComponent(returnPath)}` : "/login";
}

// `next` carries a path only, since it reaches servers and their logs, and a fragment can hold a
// secret: the link Agent Barn sends in Slack carries its secret there. The fragment of the page a
// session ended on is kept in this tab instead, long enough to log in, for that page to take back.
const RETURN_FRAGMENT_KEY = "agentbarn.return-fragment";
const RETURN_FRAGMENT_LIFETIME_MS = 15 * 60 * 1000;

type ReturnFragment = { path: string; fragment: string; keptAt: number };

/** Keep the fragment of the page at `path` in this tab while its person logs in. */
export function rememberReturnFragment(path: string, fragment: string): void {
  if (!fragment) return;
  try {
    sessionStorage.setItem(
      RETURN_FRAGMENT_KEY,
      JSON.stringify({ path, fragment, keptAt: Date.now() } satisfies ReturnFragment),
    );
  } catch {
    // Without storage the person opens the link again after logging in.
  }
}

/** The fragment kept for the page at `path`, if it was kept there in the last 15 minutes. */
export function returnFragment(path: string): string | null {
  try {
    const kept = JSON.parse(sessionStorage.getItem(RETURN_FRAGMENT_KEY) ?? "null") as Partial<ReturnFragment> | null;
    if (
      kept?.path !== path ||
      typeof kept.fragment !== "string" ||
      typeof kept.keptAt !== "number" ||
      Date.now() - kept.keptAt > RETURN_FRAGMENT_LIFETIME_MS
    ) {
      return null;
    }
    return kept.fragment;
  } catch {
    return null;
  }
}

/** Drop any kept fragment, once the page it was kept for has read it. */
export function forgetReturnFragment(): void {
  try {
    sessionStorage.removeItem(RETURN_FRAGMENT_KEY);
  } catch {
    // Nothing was kept.
  }
}
