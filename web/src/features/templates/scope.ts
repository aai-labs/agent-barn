import { linkOptions } from "@tanstack/react-router";

import type { SkillScopeRef } from "@/features/skills/scope";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import type { LinkTarget } from "@/shared/link";

export type TemplateScopeRef = { kind: "platform" } | { kind: "organization" };

export function templateScopeCacheKey(scope: TemplateScopeRef): string {
  return scope.kind;
}

export function useTemplatesBasePath(scope: TemplateScopeRef): string {
  const { selectedOrganization } = useOrganizationContext();
  if (scope.kind === "platform") return "/api/v1/platform/templates";
  if (!selectedOrganization) {
    throw new Error("No active organization is available for an organization-scoped Template request");
  }
  return `/api/v1/organizations/${selectedOrganization.id}/templates`;
}

export function useTemplateSkillsBasePath(scope: TemplateScopeRef): string {
  const { selectedOrganization } = useOrganizationContext();
  if (scope.kind === "platform") return "/api/v1/platform/skills";
  if (!selectedOrganization) {
    throw new Error("No active organization is available for an organization-scoped Skill request");
  }
  return `/api/v1/organizations/${selectedOrganization.id}/skills`;
}

export function templatesListLink(scope: TemplateScopeRef, orgId: string | null): LinkTarget {
  if (scope.kind === "platform") return linkOptions({ to: "/dashboard/platform/templates" });
  if (!orgId) return linkOptions({ to: "/dashboard" });
  return linkOptions({ to: "/dashboard/$orgId/settings", params: { orgId }, search: { tab: "templates" } });
}

export function templateDetailLink(scope: TemplateScopeRef, orgId: string | null, templateKey: string): LinkTarget {
  if (scope.kind === "platform") {
    return linkOptions({ to: "/dashboard/platform/templates/$templateKey", params: { templateKey } });
  }
  if (!orgId) return linkOptions({ to: "/dashboard" });
  return linkOptions({ to: "/dashboard/$orgId/settings/templates/$templateKey", params: { orgId, templateKey } });
}

export function templateNewLink(scope: TemplateScopeRef, orgId: string | null): LinkTarget {
  if (scope.kind === "platform") return linkOptions({ to: "/dashboard/platform/templates/new" });
  if (!orgId) return linkOptions({ to: "/dashboard" });
  return linkOptions({ to: "/dashboard/$orgId/settings/templates/new", params: { orgId } });
}

export function templateSkillScope(scope: TemplateScopeRef): SkillScopeRef {
  return scope.kind === "platform" ? { kind: "platform" } : { kind: "organization" };
}
