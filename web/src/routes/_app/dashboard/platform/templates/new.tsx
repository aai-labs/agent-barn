import { createFileRoute } from "@tanstack/react-router";
import { TemplateEditorPage } from "@/features/templates/components/template-editor-page";

function NewPlatformTemplateRoute() {
  return <TemplateEditorPage scope={{ kind: "platform" }} isNew />;
}

export const Route = createFileRoute("/_app/dashboard/platform/templates/new")({
  component: NewPlatformTemplateRoute,
});
