"use client";

import { useTemplatesBasePath, type TemplateScopeRef } from "../scope";
import {
  templateCheckKey,
  templateChecksKey,
  type TemplateCheckAddress,
  type TemplateCheckSource,
} from "../utils";

export function useTemplateCheckAddress(
  scope: TemplateScopeRef,
  templateKey: string,
  source: TemplateCheckSource,
): TemplateCheckAddress {
  return {
    path: `${useTemplatesBasePath(scope)}/${templateKey}/check`,
    query: `?source=${source}`,
    source,
    queryKey: templateCheckKey(templateKey, scope, source),
    relatedKey: templateChecksKey(templateKey, scope),
  };
}
