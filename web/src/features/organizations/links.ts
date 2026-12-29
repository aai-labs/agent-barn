import { linkOptions } from "@tanstack/react-router";

import type { OrganizationSettingsSectionKey } from "./components/organization-settings-utils";

/** An Organization's team page. */
export function organizationLink(orgId: string) {
  return linkOptions({ to: "/dashboard/$orgId", params: { orgId } });
}

/** One section of an Organization's settings. */
export function organizationSettingsLink(orgId: string, tab: OrganizationSettingsSectionKey) {
  return linkOptions({ to: "/dashboard/$orgId/settings", params: { orgId }, search: { tab } });
}
