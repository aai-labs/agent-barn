import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformOrganizationDetail } from "@/features/organizations/components/platform-organization-detail";

function PlatformOrganizationDetailPage() {
  const { id } = Route.useParams();
  return (
    <PlatformAdminOnly>
      <PlatformOrganizationDetail organizationId={id} />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/organizations/$id")({
  component: PlatformOrganizationDetailPage,
});
