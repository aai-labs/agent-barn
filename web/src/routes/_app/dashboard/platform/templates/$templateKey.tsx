import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { TemplateEditorPage } from "@/features/templates/components/template-editor-page";

function PlatformTemplateDetailRoute() {
  const { templateKey } = Route.useParams();

  return (
    <PlatformAdminOnly>
      <TemplateEditorPage scope={{ kind: "platform" }} templateKey={templateKey} />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/templates/$templateKey")({
  component: PlatformTemplateDetailRoute,
});
