import { useTemplatesBasePath, type TemplateScopeRef } from "../scope";
import { templateCheckKey, templateChecksKey, type TemplateCheckAddress, type TemplateCheckSource } from "../utils";

export function useTemplateCheckAddress(
  scope: TemplateScopeRef,
  templateKey: string,
  source: TemplateCheckSource,
): TemplateCheckAddress {
  const basePath = useTemplatesBasePath(scope);
  return {
    path: `${basePath}/${templateKey}/check`,
    query: `?source=${source}`,
    source,
    queryKey: templateCheckKey(templateKey, basePath, source),
    relatedKey: templateChecksKey(templateKey, basePath),
  };
}
