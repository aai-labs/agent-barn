import { safeReturnPath } from "@/auth/return-path";

/** The page someone was sent to sign in from, kept in this tab while they onboard: coming
 *  back from the payment provider's page, the address no longer carries it. */

const KEY = "onboarding:return-path";

/** The page to return to once onboarding is done: the one in the address, else the one kept earlier. */
export function rememberOnboardingReturnPath(next: string | null | undefined): string | null {
  const fromAddress = safeReturnPath(next);
  try {
    if (fromAddress) sessionStorage.setItem(KEY, fromAddress);
    return fromAddress ?? safeReturnPath(sessionStorage.getItem(KEY));
  } catch {
    return fromAddress;
  }
}

export function forgetOnboardingReturnPath() {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // Storage unavailable: nothing was kept.
  }
}
