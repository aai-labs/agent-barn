import type { CurrentUserContext } from "@/auth/schemas";

/** The one Platform page a Platform Viewer opens. */
export const PLATFORM_USAGE_PATH = "/dashboard/platform/usage";

/** May open Platform View at all: a Platform Administrator, or a Platform Viewer for Usage alone. */
export function entersPlatform(user: Pick<CurrentUserContext, "isPlatformAdmin" | "isPlatformViewer">): boolean {
  return user.isPlatformAdmin || user.isPlatformViewer;
}

/** Reads Platform Usage and nothing else of the platform. Mirrors the API's `require_platform_viewer`. */
export function isPlatformViewerOnly(user: Pick<CurrentUserContext, "isPlatformAdmin" | "isPlatformViewer">): boolean {
  return !user.isPlatformAdmin && user.isPlatformViewer;
}
