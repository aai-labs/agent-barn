import { createFileRoute } from "@tanstack/react-router";
import { PlatformOrganizationDetail } from "@/features/organizations/components/platform-organization-detail";

function PlatformOrganizationDetailPage() {
  const { id } = Route.useParams();
  return <PlatformOrganizationDetail organizationId={id} />;
}

export const Route = createFileRoute("/_app/dashboard/platform/organizations/$id")({
  component: PlatformOrganizationDetailPage,
});
