import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import {
  TemplateDraftReadSchema,
  TemplatePublishedReadSchema,
  type CreateTemplateDraft,
  type TemplateDraft,
  type TemplateDraftFields,
} from "../schemas";
import { useTemplatesBasePath, type TemplateScopeRef } from "../scope";
import { templateCheckKey, templateDraftKey, templateLineagesKey, templateVersionsKey } from "../utils";

export function useCreateTemplateDraft(scope: TemplateScopeRef) {
  const queryClient = useQueryClient();
  const basePath = useTemplatesBasePath(scope);

  return useMutation({
    mutationFn: async (data: CreateTemplateDraft) => {
      const response = await api.post<TemplateDraft>(basePath, data, {
        schema: TemplateDraftReadSchema,
      });
      return response.data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(templateDraftKey(data.templateKey, basePath), data);
      void queryClient.invalidateQueries({ queryKey: templateLineagesKey(basePath) });
    },
  });
}

export function useStartTemplateDraft(scope: TemplateScopeRef) {
  const queryClient = useQueryClient();
  const basePath = useTemplatesBasePath(scope);

  return useMutation({
    mutationFn: async ({
      templateKey,
      sourceVersion,
      sourceScope,
    }: {
      templateKey: string;
      sourceVersion?: number;
      sourceScope?: "organization" | "platform";
    }) => {
      const params = new URLSearchParams();
      if (sourceVersion !== undefined) params.set("source_version", String(sourceVersion));
      if (scope.kind === "organization" && sourceScope) params.set("source_scope", sourceScope);
      const query = params.size ? `?${params}` : "";
      const response = await api.post<TemplateDraft>(`${basePath}/${templateKey}/draft${query}`, undefined, {
        schema: TemplateDraftReadSchema,
      });
      return response.data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(templateDraftKey(data.templateKey, basePath), data);
      void queryClient.resetQueries({ queryKey: templateCheckKey(data.templateKey, basePath, "draft") });
      void queryClient.invalidateQueries({ queryKey: templateLineagesKey(basePath) });
    },
  });
}

export function useUpdateTemplateDraft(scope: TemplateScopeRef) {
  const queryClient = useQueryClient();
  const basePath = useTemplatesBasePath(scope);

  return useMutation({
    mutationFn: async ({ templateKey, ...data }: TemplateDraftFields & { templateKey: string }) => {
      const response = await api.patch<TemplateDraft>(`${basePath}/${templateKey}/draft`, data, {
        schema: TemplateDraftReadSchema,
      });
      return response.data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(templateDraftKey(data.templateKey, basePath), data);
      void queryClient.resetQueries({ queryKey: templateCheckKey(data.templateKey, basePath, "draft") });
      void queryClient.invalidateQueries({ queryKey: templateLineagesKey(basePath) });
    },
  });
}

export function useDiscardTemplateDraft(scope: TemplateScopeRef) {
  const queryClient = useQueryClient();
  const basePath = useTemplatesBasePath(scope);

  return useMutation({
    mutationFn: async (templateKey: string) => {
      await api.delete(`${basePath}/${templateKey}/draft`);
      return templateKey;
    },
    onSuccess: (templateKey) => {
      queryClient.removeQueries({ queryKey: templateDraftKey(templateKey, basePath) });
      queryClient.removeQueries({ queryKey: templateCheckKey(templateKey, basePath, "draft") });
      void queryClient.invalidateQueries({ queryKey: templateLineagesKey(basePath) });
    },
  });
}

export function usePublishTemplateDraft(scope: TemplateScopeRef) {
  const queryClient = useQueryClient();
  const basePath = useTemplatesBasePath(scope);

  return useMutation({
    mutationFn: async (templateKey: string) => {
      const response = await api.post<{ id: string; templateKey: string; version: number }>(
        `${basePath}/${templateKey}/draft/publish`,
        undefined,
        { schema: TemplatePublishedReadSchema },
      );
      return response.data;
    },
    onSuccess: (data) => {
      queryClient.removeQueries({ queryKey: templateDraftKey(data.templateKey, basePath) });
      queryClient.removeQueries({ queryKey: templateCheckKey(data.templateKey, basePath, "draft") });
      void queryClient.resetQueries({ queryKey: templateCheckKey(data.templateKey, basePath, "published") });
      void queryClient.invalidateQueries({ queryKey: templateVersionsKey(data.templateKey, basePath) });
      void queryClient.invalidateQueries({ queryKey: templateLineagesKey(basePath) });
    },
  });
}
