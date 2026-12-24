import {
  CatchBoundary,
  createFileRoute,
  type ErrorComponentProps,
  Outlet,
  useLocation,
  useRouter,
} from "@tanstack/react-router";

import { AuthLoadingFallback } from "@/auth/components/auth-loading-fallback";
import { currentUserContextQuery } from "@/auth/hooks/use-current-user-context";
import { useAuthStore } from "@/auth/providers/auth-store";
import { SessionExpirationHandler } from "@/auth/providers/session-expiration-handler";
import { AccountLoadError, UserContextProvider } from "@/auth/providers/user-context-provider";
import { RouteErrorState } from "@/components/route-error-state";
import { OrganizationProvider } from "@/features/organizations/providers/organization-provider";

/**
 * Every page that needs a session sits under this layout: it loads the account and its
 * Organizations before a page renders, and sends an ended session to log in. The
 * signed-out pages (`_auth`) are outside it.
 */
function SignedInLayout() {
  const isSessionExpired = useAuthStore((state) => state.isSessionExpired);
  const pathname = useLocation({ select: (location) => location.pathname });
  if (isSessionExpired) return <SessionExpirationHandler />;

  return (
    <UserContextProvider>
      <OrganizationProvider>
        {/* A page beneath that fails is the page's failure: the account has loaded by
            now. Without this, it would reach this route's errorComponent, which speaks of
            the account. The dashboard catches its own pages inside its shell. */}
        <CatchBoundary getResetKey={() => pathname} errorComponent={PageUnavailable}>
          <Outlet />
        </CatchBoundary>
      </OrganizationProvider>
    </UserContextProvider>
  );
}

/**
 * A page outside the dashboard failed (onboarding, a connection link, OAuth consent).
 * Retrying reloads the document: the usual failure is the page's code not arriving, and the
 * browser keeps a failed module import failed until the document reloads. (The router has
 * already reloaded once by itself, which is how a tab left open across a deploy recovers.)
 */
function PageUnavailable({ error }: ErrorComponentProps) {
  if ((error as { status?: number }).status === 401) return <SessionExpirationHandler />;
  return (
    <RouteErrorState
      error={error instanceof Error ? error : new Error(String(error))}
      reset={() => window.location.reload()}
      description="This page didn't finish loading. Reload it to try again."
      className="min-h-svh"
    />
  );
}

/** The account could not be read: an ended session goes to log in, anything else offers a retry. */
function AccountUnavailable({ error, reset }: ErrorComponentProps) {
  const router = useRouter();
  if ((error as { status?: number }).status === 401) return <SessionExpirationHandler />;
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
