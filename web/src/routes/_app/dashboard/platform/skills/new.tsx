import { createFileRoute } from "@tanstack/react-router";
import { SkillNewPage } from "@/features/skills/components/skill-new-page";

function PlatformSkillNewRoute() {
  return <SkillNewPage scope={{ kind: "platform" }} />;
}

export const Route = createFileRoute("/_app/dashboard/platform/skills/new")({
  component: PlatformSkillNewRoute,
});
