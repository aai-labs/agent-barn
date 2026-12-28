import { safeReturnPath } from "@/auth/return-path";

/** The page someone was sent to sign in from, kept in this tab while they onboard: coming
 *  back from the payment provider's page, the address no longer carries it. */

const KEY = "onboarding:return-path";
const ONBOARDING_PATH = "/onboarding";
const RELATIVE_BASE = "http://return.path";

/** The page to return to once onboarding is done: the one in the address, else the one kept earlier. */
export function rememberOnboardingReturnPath(next: string | null | undefined): string | null {
  const fromAddress = outsideOnboarding(safeReturnPath(next));
  try {
    if (fromAddress) sessionStorage.setItem(KEY, fromAddress);
    return fromAddress ?? safeReturnPath(sessionStorage.getItem(KEY));
  } catch {
    return fromAddress;
  }
}

/** A path back into onboarding gives way to its own `next`: onboarding never returns to itself. */
function outsideOnboarding(path: string | null): string | null {
  let current = path;
  while (current !== null) {
    const url = new URL(current, RELATIVE_BASE);
    if (url.pathname.replace(/\/+$/, "") !== ONBOARDING_PATH) return current;
    current = safeReturnPath(url.searchParams.get("next"));
  }
  return null;
}

export function forgetOnboardingReturnPath() {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // Storage unavailable: nothing was kept.
  }
}
