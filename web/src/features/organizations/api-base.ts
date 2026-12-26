/** Where an Organization's API lives. A query keyed by the Organization's id builds its address from that id. */
export function organizationApiBase(organizationId: string): string {
  return `/api/v1/organizations/${organizationId}`;
}
