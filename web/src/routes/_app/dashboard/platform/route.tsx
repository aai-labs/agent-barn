import { createFileRoute, redirect, type ErrorComponentProps } from "@tanstack/react-router";

import { PlatformAdminRequired } from "@/auth/components/platform-admin-required";
import { PLATFORM_USAGE_PATH, isPlatformUsagePath, isPlatformViewerOnly } from "@/features/platform-usage/access";

class NotPlatformAdmin extends Error {}

function PlatformError({ error }: ErrorComponentProps) {
  if (error instanceof NotPlatformAdmin) return <PlatformAdminRequired />;
  // Anything else is the dashboard's to show.
  throw error;
}

/**
 * Platform View: every page beneath is for Platform admins, checked once here. A Platform
 * Viewer opens the Usage pages alone and is sent to Usage from any other, as the API
 * refuses them everything else.
 */
export const Route = createFileRoute("/_app/dashboard/platform")({
  beforeLoad: ({ context, location }) => {
    if (context.user.isPlatformAdmin) return;
    if (isPlatformViewerOnly(context.user)) {
      if (!isPlatformUsagePath(location.pathname)) throw redirect({ to: PLATFORM_USAGE_PATH, replace: true });
      return;
    }
    throw new NotPlatformAdmin();
  },
  errorComponent: PlatformError,
});
