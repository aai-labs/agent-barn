import { createFileRoute } from "@tanstack/react-router";

import type { Agent } from "@/features/agents/schemas";
import { agentsKey } from "@/features/agents/utils";

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id")({
  // What is cached about an Agent is keyed by its id alone, since the id is unique across
  // Organizations. An address that names another Organization for it must not show that
  // copy: drop it, so the page asks this Organization, which answers that it has no such Agent.
  beforeLoad: ({ context, params }) => {
    const cached = context.queryClient.getQueryData<Agent>(agentsKey.detail(params.id));
    if (cached && cached.organizationId !== params.orgId) {
      context.queryClient.removeQueries({ queryKey: agentsKey.detail(params.id) });
    }
  },
});
