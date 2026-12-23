import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { TemplateEditorPage } from "@/features/templates/components/template-editor-page";

function NewPlatformTemplateRoute() {
  return (
    <PlatformAdminOnly>
      <TemplateEditorPage scope={{ kind: "platform" }} isNew />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/templates/new")({
  component: NewPlatformTemplateRoute,
});
