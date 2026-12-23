import { createFileRoute } from "@tanstack/react-router";
import { UsersGrid } from "@/features/users/components/users-grid";

function PlatformUsersPage() {
  return <UsersGrid />;
}

export const Route = createFileRoute("/_app/dashboard/platform/users/")({
  component: PlatformUsersPage,
});
