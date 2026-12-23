import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformSkillsPage } from "@/features/skills/components/platform-skills-page";

function PlatformSkillsRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformSkillsPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/skills/")({
  component: PlatformSkillsRoute,
});
