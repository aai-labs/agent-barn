import { createFileRoute } from "@tanstack/react-router";
import { OrganizationDetail } from "@/features/organizations/components/organization-detail";

function OrganizationMembersPage() {
  const { orgId } = Route.useParams();
  return <OrganizationDetail organizationId={orgId} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/members")({
  component: OrganizationMembersPage,
});
