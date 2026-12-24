import { createFileRoute, redirect } from "@tanstack/react-router";

import { canManageOrganization } from "@/features/organizations/access";
import { TemplateEditorPage } from "@/features/templates/components/template-editor-page";
import { templatesListLink } from "@/features/templates/scope";

function OrganizationTemplateNewRoute() {
  return <TemplateEditorPage scope={{ kind: "organization" }} isNew canManage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/settings/templates/new")({
  // Only Owners and Admins add a template; anyone else goes back to the list.
  beforeLoad: ({ context, params }) => {
    if (!canManageOrganization(context.user, params.orgId)) {
      throw redirect({ ...templatesListLink({ kind: "organization" }, params.orgId), replace: true });
    }
  },
  component: OrganizationTemplateNewRoute,
});
