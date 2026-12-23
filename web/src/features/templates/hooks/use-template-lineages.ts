import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { TemplateLineageSummariesSchema, type TemplateLineageSummary } from "../schemas";
import { useTemplatesBasePath, type TemplateScopeRef } from "../scope";
import { templateLineagesKey } from "../utils";

export function useTemplateLineages(scope: TemplateScopeRef, enabled = true) {
  const basePath = useTemplatesBasePath(scope);
  const path = scope.kind === "platform" ? basePath : `${basePath}/lineages`;
  // eslint-disable-next-line @tanstack/query/exhaustive-deps -- the path follows from basePath, which names the scope
  const query = useQuery({
    queryKey: templateLineagesKey(basePath),
    queryFn: async () => {
      const response = await api.get<TemplateLineageSummary[]>(path, {
        schema: TemplateLineageSummariesSchema,
      });
      return response.data;
    },
    enabled,
  });

  return {
    lineages: query.data ?? [],
    isLoading: query.isLoading,
    error: query.error,
    refetch: query.refetch,
  };
}
