import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { UserDetail } from "@/features/users/components/user-detail";

function PlatformUserDetailPage() {
  const { id } = Route.useParams();
  return (
    <PlatformAdminOnly>
      <UserDetail userId={id} />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/users/$id")({
  component: PlatformUserDetailPage,
});
