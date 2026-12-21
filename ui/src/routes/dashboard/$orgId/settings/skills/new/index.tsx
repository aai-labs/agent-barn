import { createFileRoute } from "@tanstack/react-router";
import { SkillNewPage } from "@/features/skills/components/skill-new-page";

function SkillNewRoute() {
  return <SkillNewPage scope={{ kind: "organization" }} />;
}

export const Route = createFileRoute("/dashboard/$orgId/settings/skills/new/")({
  component: SkillNewRoute,
});
