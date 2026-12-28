import { createFileRoute } from "@tanstack/react-router";
import { TemplateEditorPage } from "@/features/templates/components/template-editor-page";

function PlatformTemplateDetailRoute() {
  const { templateKey } = Route.useParams();

  return <TemplateEditorPage scope={{ kind: "platform" }} templateKey={templateKey} />;
}

export const Route = createFileRoute("/_app/dashboard/platform/templates/$templateKey")({
  component: PlatformTemplateDetailRoute,
});
