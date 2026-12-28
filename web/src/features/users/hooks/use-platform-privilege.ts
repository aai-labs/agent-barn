import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { InfiniteData } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { type PaginatedUsers, type PlatformUserRead, PlatformUserReadSchema } from "../schemas";
import { usersKey } from "../utils";

/** Platform Privilege (`admin`) administers the platform; Platform Viewer (`viewer`) only reads its Usage page. */
export type PlatformAccess = "admin" | "viewer";

type PlatformAccessChange = {
  userId: string;
  access: PlatformAccess;
  grant: boolean;
  reason: string;
};

function accessRequest(access: PlatformAccess, grant: boolean, reason: string) {
  return access === "admin"
    ? { path: "platform-privilege", body: { isPlatformAdmin: grant, reason } }
    : { path: "platform-viewer", body: { isPlatformViewer: grant, reason } };
}

export function usePlatformAccess() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async ({ userId, access, grant, reason }: PlatformAccessChange) => {
      const { path, body } = accessRequest(access, grant, reason);
      const response = await api.patch(`/api/v1/platform/users/${userId}/${path}`, body, {
        schema: PlatformUserReadSchema,
      });
      return response.data;
    },
    onSuccess: (data, variables) => {
      // Write the fresh user straight into every cached list page and the detail
      // query, so the grid and detail views flip immediately — don't wait on a
      // background refetch to land before the button reflects the new state.
      queryClient.setQueryData(usersKey.detail(variables.userId), (previous: PlatformUserRead | undefined) =>
        previous ? { ...previous, ...data } : previous,
      );

      queryClient.setQueriesData<InfiniteData<PaginatedUsers>>({ queryKey: usersKey.lists() }, (previous) => {
        if (!previous) return previous;
        return {
          ...previous,
          pages: previous.pages.map((page) => ({
            ...page,
            items: page.items.map((item) => (item.id === variables.userId ? { ...item, ...data } : item)),
          })),
        };
      });

      void queryClient.invalidateQueries({ queryKey: usersKey.lists() });
      void queryClient.invalidateQueries({
        queryKey: usersKey.detail(variables.userId),
      });
    },
  });
}
