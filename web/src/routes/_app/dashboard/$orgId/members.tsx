import { createFileRoute } from "@tanstack/react-router";
import { requireOrganizationManager } from "@/features/organizations/access";
import { OrganizationDetail } from "@/features/organizations/components/organization-detail";

function OrganizationMembersPage() {
  const { orgId } = Route.useParams();
  return <OrganizationDetail organizationId={orgId} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/members")({
  beforeLoad: requireOrganizationManager,
  component: OrganizationMembersPage,
});
