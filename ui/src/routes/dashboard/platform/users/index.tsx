import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { UsersGrid } from "@/features/users/components/users-grid";

function PlatformUsersPage() {
  return (
    <PlatformAdminOnly>
      <UsersGrid />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/dashboard/platform/users/")({
  component: PlatformUsersPage,
});
