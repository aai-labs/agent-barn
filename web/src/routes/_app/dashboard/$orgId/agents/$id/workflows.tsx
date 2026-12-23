import { createFileRoute, redirect } from "@tanstack/react-router";
import { z } from "zod";

import { oneOf, page, text } from "@/shared/search";

/** The Agent's old Workflows page. Its links still open: each goes to where its subject lives now. */
export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/workflows")({
  validateSearch: z.object({
    workflow: text,
    workflowView: oneOf(["overview", "history", "runs"]),
    workflowVersionPage: page,
    workflowRun: text,
    workflowRunPage: page,
  }),
  beforeLoad: ({ params, search }) => {
    // A saved workflow belongs to the Organization now, so old workflow links open it there.
    if (search.workflow && !search.workflowRun) {
      throw redirect({
        to: "/dashboard/$orgId/workflows",
        params: { orgId: params.orgId },
        search: {
          workflow: search.workflow,
          workflowView: search.workflowView,
          workflowVersionPage: search.workflowVersionPage,
        },
      });
    }
    throw redirect({
      to: "/dashboard/$orgId/agents/$id",
      params,
      search: { tab: "workflows", workflowRun: search.workflowRun, workflowRunPage: search.workflowRunPage },
    });
  },
});
