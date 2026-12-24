import { createFileRoute } from "@tanstack/react-router";

import { useActiveOrgRole } from "@/features/organizations/hooks/use-active-org-role";
import { TemplateEditorPage } from "@/features/templates/components/template-editor-page";

function OrganizationTemplateDetailRoute() {
  const { templateKey } = Route.useParams();
  const { canManage } = useActiveOrgRole();

  return <TemplateEditorPage scope={{ kind: "organization" }} templateKey={templateKey} canManage={canManage} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/settings/templates/$templateKey")({
  component: OrganizationTemplateDetailRoute,
});
