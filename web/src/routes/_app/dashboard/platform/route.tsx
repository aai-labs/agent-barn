import { createFileRoute, type ErrorComponentProps } from "@tanstack/react-router";

import { PlatformAdminRequired } from "@/auth/components/platform-admin-required";

class NotPlatformAdmin extends Error {}

function PlatformError({ error }: ErrorComponentProps) {
  if (error instanceof NotPlatformAdmin) return <PlatformAdminRequired />;
  // Anything else is the dashboard's to show.
  throw error;
}

/** Platform View: every page beneath is for Platform admins, checked once here. */
export const Route = createFileRoute("/_app/dashboard/platform")({
  beforeLoad: ({ context }) => {
    if (!context.user.isPlatformAdmin) throw new NotPlatformAdmin();
  },
  errorComponent: PlatformError,
});
