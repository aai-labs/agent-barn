import { createFileRoute } from "@tanstack/react-router";
import { PlatformSkillsPage } from "@/features/skills/components/platform-skills-page";

function PlatformSkillsRoute() {
  return <PlatformSkillsPage />;
}

export const Route = createFileRoute("/_app/dashboard/platform/skills/")({
  component: PlatformSkillsRoute,
});
