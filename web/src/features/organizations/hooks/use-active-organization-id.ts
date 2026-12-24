import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

/** The id of the Organization the page works in. For hooks that only run inside one: it throws without it. */
export function useActiveOrganizationId(): string {
  const { selectedOrganization } = useOrganizationContext();
  if (!selectedOrganization) {
    throw new Error("No active organization is available for an organization-scoped request");
  }
  return selectedOrganization.id;
}
