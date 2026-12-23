import { createFileRoute } from "@tanstack/react-router";
import { OrganizationsGrid } from "@/features/organizations/components/organizations-grid";

function PlatformOrganizationsPage() {
  return <OrganizationsGrid />;
}

export const Route = createFileRoute("/_app/dashboard/platform/organizations/")({
  component: PlatformOrganizationsPage,
});
