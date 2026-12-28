import { createFileRoute } from "@tanstack/react-router";
import { UserDetail } from "@/features/users/components/user-detail";

function PlatformUserDetailPage() {
  const { id } = Route.useParams();
  return <UserDetail userId={id} />;
}

export const Route = createFileRoute("/_app/dashboard/platform/users/$id")({
  component: PlatformUserDetailPage,
});
