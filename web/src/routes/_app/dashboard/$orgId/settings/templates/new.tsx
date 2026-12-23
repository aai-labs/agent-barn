import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect } from "react";

import { useActiveOrgRole } from "@/features/organizations/hooks/use-active-org-role";
import { TemplateEditorPage } from "@/features/templates/components/template-editor-page";
import { templatesListLink } from "@/features/templates/scope";

function OrganizationTemplateNewRoute() {
  const navigate = useNavigate();
  const { orgId } = Route.useParams();
  const { canManage, selectedOrganization } = useActiveOrgRole();
  const isDenied = Boolean(selectedOrganization) && !canManage;

  useEffect(() => {
    if (isDenied) {
      void navigate({ ...templatesListLink({ kind: "organization" }, orgId), replace: true });
    }
  }, [isDenied, orgId, navigate]);

  if (isDenied) return null;
  return <TemplateEditorPage scope={{ kind: "organization" }} isNew canManage={canManage} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/settings/templates/new")({
  component: OrganizationTemplateNewRoute,
});
