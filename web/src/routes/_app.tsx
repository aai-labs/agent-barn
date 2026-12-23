import { createFileRoute, Outlet } from "@tanstack/react-router";

import { useAuthStore } from "@/auth/providers/auth-store";
import { SessionExpirationHandler } from "@/auth/providers/session-expiration-handler";
import { UserContextProvider } from "@/auth/providers/user-context-provider";
import { OrganizationProvider } from "@/features/organizations/providers/organization-provider";

/**
 * Every page that needs a session sits under this layout: it loads the account and its
 * Organizations before a page renders, and sends an ended session to log in. The
 * signed-out pages (`_auth`) and a Share Link page (`s`) are outside it.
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

export const Route = createFileRoute("/_app")({
  component: SignedInLayout,
});
