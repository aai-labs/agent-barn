import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

/** The active Organization's id, for a request or a cache key scoped to it. */
export function useOrganizationId(): string {
  const { selectedOrganization } = useOrganizationContext();
  if (!selectedOrganization) {
    throw new Error("No active organization is available for an organization-scoped request");
  }
  return selectedOrganization.id;
}

export function useOrganizationApiBase(): string {
  return `/api/v1/organizations/${useOrganizationId()}`;
}
