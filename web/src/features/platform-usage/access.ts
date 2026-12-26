import type { CurrentUserContext } from "@/auth/schemas";

/** Where a Platform Viewer lands; they open this page and the Usage pages beneath it. */
export const PLATFORM_USAGE_PATH = "/dashboard/platform/usage";

/** A page a Platform Viewer may open: Usage's Overview, Organizations or an Organization's page. */
export function isPlatformUsagePath(pathname: string): boolean {
  return pathname === PLATFORM_USAGE_PATH || pathname.startsWith(`${PLATFORM_USAGE_PATH}/`);
}

/** May open Platform View at all: a Platform Administrator, or a Platform Viewer for Usage alone. */
export function entersPlatform(user: Pick<CurrentUserContext, "isPlatformAdmin" | "isPlatformViewer">): boolean {
  return user.isPlatformAdmin || user.isPlatformViewer;
}

/** Reads Platform Usage and nothing else of the platform. Mirrors the API's `require_platform_viewer`. */
export function isPlatformViewerOnly(user: Pick<CurrentUserContext, "isPlatformAdmin" | "isPlatformViewer">): boolean {
  return !user.isPlatformAdmin && user.isPlatformViewer;
}
