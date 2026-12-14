"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { TemplateCheckSchema, type TemplateCheck } from "../schemas";
import { useTemplatesBasePath, type TemplateScopeRef } from "../scope";
import { templateCheckKey, type TemplateCheckSource } from "../utils";

const POLL_INTERVAL_MS = 3_000;

export function useTemplateCheck(
  scope: TemplateScopeRef,
  templateKey: string,
  source: TemplateCheckSource,
  enabled: boolean,
) {
  const queryClient = useQueryClient();
  const url = `${useTemplatesBasePath(scope)}/${templateKey}/check?source=${source}`;
  const queryKey = templateCheckKey(templateKey, scope, source);
  const query = useQuery({
    queryKey,
    queryFn: async () =>
      (await api.get<TemplateCheck>(url, { schema: TemplateCheckSchema })).data,
    enabled,
    refetchInterval: (current) =>
      current.state.data?.status === "QUEUED" || current.state.data?.status === "RUNNING"
        ? POLL_INTERVAL_MS
        : false,
  });
  const start = useMutation({
    mutationFn: async () =>
      (await api.post<TemplateCheck>(url, undefined, { schema: TemplateCheckSchema })).data,
    onSuccess: (check) => queryClient.setQueryData(queryKey, check),
  });

  return {
    check: query.data,
    checkError: query.error,
    refetchCheck: query.refetch,
    startCheck: start.mutate,
    startError: start.error,
    isStartingCheck: start.isPending,
  };
}
