import { createFileRoute, type ErrorComponentProps, Outlet, useRouter } from "@tanstack/react-router";

import { AuthLoadingFallback } from "@/auth/components/auth-loading-fallback";
import { currentUserContextQuery } from "@/auth/hooks/use-current-user-context";
import { useAuthStore } from "@/auth/providers/auth-store";
import { SessionExpirationHandler } from "@/auth/providers/session-expiration-handler";
import { AccountLoadError, UserContextProvider } from "@/auth/providers/user-context-provider";
import { OrganizationProvider } from "@/features/organizations/providers/organization-provider";

/**
 * Every page that needs a session sits under this layout: it loads the account and its
 * Organizations before a page renders, and sends an ended session to log in. The
 * signed-out pages (`_auth`) are outside it.
 */
function SignedInLayout() {
  const isSessionExpired = useAuthStore((state) => state.isSessionExpired);
  if (isSessionExpired) return <SessionExpirationHandler />;

  return (
    <UserContextProvider>
      <OrganizationProvider>
        <Outlet />
      </OrganizationProvider>
    </UserContextProvider>
  );
}

/** The account could not be read: an ended session goes to log in, anything else offers a retry. */
function AccountUnavailable({ error, reset }: ErrorComponentProps) {
  const router = useRouter();
  const isSessionExpired = useAuthStore((state) => state.isSessionExpired);
  // A refused refresh ends the session even when the account read then failed otherwise.
  if (isSessionExpired || (error as { status?: number }).status === 401) return <SessionExpirationHandler />;
  return (
    <AccountLoadError
      error={error}
      onRetry={() => {
        reset();
        void router.invalidate();
      }}
    />
  );
}

export const Route = createFileRoute("/_app")({
  // The account, for the guards of the routes beneath (`context.user`). It is read once
  // and kept by the query cache, so later navigations pass straight through; components
  // read it from `useCurrentUser`, which also follows its changes.
  beforeLoad: async ({ context }) => {
    const { data: user } = await context.queryClient.ensureQueryData(currentUserContextQuery);
    return { user };
  },
  pendingComponent: () => <AuthLoadingFallback message="Loading your account…" />,
  // The router keeps the first waiting screen it paints for the whole load. The account
  // usually arrives within this delay (index.html starts its read), which leaves a page
  // that waits on the API itself (onboarding, the dashboard root) to show its own screen.
  pendingMs: 200,
  pendingMinMs: 0,
  errorComponent: AccountUnavailable,
  component: SignedInLayout,
});
