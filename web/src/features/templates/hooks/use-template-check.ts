import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { toastError } from "@/shared/toast";

import { TemplateCheckSchema, type TemplateCheck } from "../schemas";
import type { TemplateCheckAddress } from "../utils";

const POLL_INTERVAL_MS = 3_000;

export function useTemplateCheck({ path, query: search, queryKey, relatedKey }: TemplateCheckAddress) {
  const queryClient = useQueryClient();
  const url = `${path}${search}`;
  // eslint-disable-next-line @tanstack/query/exhaustive-deps -- the address pairs the URL with its key
  const query = useQuery({
    queryKey,
    queryFn: async () => (await api.get<TemplateCheck>(url, { schema: TemplateCheckSchema })).data,
    refetchInterval: (current) =>
      current.state.data?.status === "QUEUED" || current.state.data?.status === "RUNNING" ? POLL_INTERVAL_MS : false,
  });
  const start = useMutation({
    mutationFn: async () => (await api.post<TemplateCheck>(url, undefined, { schema: TemplateCheckSchema })).data,
    onSuccess: (check) => queryClient.setQueryData(queryKey, check),
  });
  const dismissal = useMutation({
    mutationFn: async ({ conflictId, dismissed }: { conflictId: string; dismissed: boolean }) => {
      const dismissalUrl = `${path}/dismissals/${conflictId}${search}`;
      await (dismissed ? api.post(dismissalUrl) : api.delete(dismissalUrl));
    },
    onError: (error) => toastError(error, "Could not save the change."),
    onSettled: () => queryClient.invalidateQueries({ queryKey: relatedKey }),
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
