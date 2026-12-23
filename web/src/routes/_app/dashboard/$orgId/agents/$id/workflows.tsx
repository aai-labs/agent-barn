import { createFileRoute, redirect } from "@tanstack/react-router";

const WORKFLOW_KEYS = ["workflowView", "workflowVersionPage"];
const RUN_KEYS = ["workflowRun", "workflowRunPage"];

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/workflows")({
  beforeLoad: ({ params, search }) => {
    const current = search as Record<string, string | string[] | undefined>;
    const pick = (keys: string[]) =>
      Object.fromEntries(keys.flatMap((key) => (typeof current[key] === "string" ? [[key, current[key]]] : [])));
    // A saved workflow belongs to the Organization now, so old workflow links open it there.
    if (typeof current.workflow === "string" && typeof current.workflowRun !== "string") {
      throw redirect({
        to: "/dashboard/$orgId/workflows",
        params: { orgId: params.orgId },
        search: { workflow: current.workflow, ...pick(WORKFLOW_KEYS) } as never,
      });
    }
    throw redirect({
      to: "/dashboard/$orgId/agents/$id",
      params,
      search: { tab: "workflows", ...pick(RUN_KEYS) } as never,
    });
  },
});
