import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { oneOfOr } from "@/shared/search";
import {
  PLATFORM_SETTINGS_SECTION_KEYS,
  PlatformSettings,
} from "@/features/platform-settings/components/platform-settings";

function PlatformSettingsRoute() {
  return <PlatformSettings />;
}

export const Route = createFileRoute("/_app/dashboard/platform/settings")({
  // In the address so a section can be linked to, e.g. ?section=playbooks.
  validateSearch: z.object({ section: oneOfOr(PLATFORM_SETTINGS_SECTION_KEYS, "agent-memory") }),
  search: { middlewares: [stripSearchParams({ section: "agent-memory" })] },
  component: PlatformSettingsRoute,
  head: () => ({ meta: [{ title: "Platform Settings | Agent Barn" }] }),
});
