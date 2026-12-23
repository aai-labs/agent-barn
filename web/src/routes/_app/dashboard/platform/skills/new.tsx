import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { SkillNewPage } from "@/features/skills/components/skill-new-page";

function PlatformSkillNewRoute() {
  return (
    <PlatformAdminOnly>
      <SkillNewPage scope={{ kind: "platform" }} />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/skills/new")({
  component: PlatformSkillNewRoute,
});
