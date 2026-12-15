"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { toastError } from "@/shared/toast";

import { TemplateCheckSchema, type TemplateCheck } from "../schemas";
import { useTemplatesBasePath, type TemplateScopeRef } from "../scope";
import { templateCheckKey, templateChecksKey, type TemplateCheckSource } from "../utils";

const POLL_INTERVAL_MS = 3_000;

export function useTemplateCheck(
  scope: TemplateScopeRef,
  templateKey: string,
  source: TemplateCheckSource,
  enabled: boolean,
) {
  const queryClient = useQueryClient();
  const checkPath = `${useTemplatesBasePath(scope)}/${templateKey}/check`;
  const url = `${checkPath}?source=${source}`;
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
  const dismissal = useMutation({
    mutationFn: async ({ conflictId, dismissed }: { conflictId: string; dismissed: boolean }) => {
      const dismissalUrl = `${checkPath}/dismissals/${conflictId}?source=${source}`;
      await (dismissed ? api.post(dismissalUrl) : api.delete(dismissalUrl));
    },
    onError: (error) => toastError(error, "Could not save the change."),
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: templateChecksKey(templateKey, scope) }),
  });

  return {
    check: query.data,
    checkError: query.error,
    refetchCheck: query.refetch,
    startCheck: start.mutate,
    startError: start.error,
    isStartingCheck: start.isPending,
    setDismissed: dismissal.mutate,
    isSavingDismissal: dismissal.isPending,
  };
}
