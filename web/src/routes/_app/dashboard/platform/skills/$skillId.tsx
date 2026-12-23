import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { text } from "@/shared/search";
import { useParams } from "@/shared/navigation";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { useCurrentUser } from "@/auth/providers/user-context-provider";
import { SkillDetailPage } from "@/features/skills/components/skill-detail-page";

function PlatformSkillDetail() {
  const params = useParams();
  const skillId = typeof params?.skillId === "string" ? params.skillId : null;
  const { user } = useCurrentUser();
  const { edit } = Route.useSearch();

  if (!skillId) return null;
  return (
    <SkillDetailPage
      skillId={skillId}
      scope={{ kind: "platform" }}
      canManage={user.isPlatformAdmin}
      autoOpenEditor={edit === "1"}
    />
  );
}

function PlatformSkillDetailRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformSkillDetail />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/skills/$skillId")({
  validateSearch: z.object({ edit: text }),
  component: PlatformSkillDetailRoute,
});
