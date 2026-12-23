import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { TASK_STATUSES, TASK_VIEWS } from "@/features/tasks/utils";
import { oneOf, oneOfOr, text } from "@/shared/search";

import { OrganizationTasksPage } from "@/features/tasks/components/organization-tasks-page";

function OrganizationTasksRoute() {
  return <OrganizationTasksPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/tasks")({
  validateSearch: z.object({
    agent: text,
    status: oneOf(TASK_STATUSES),
    view: oneOfOr(TASK_VIEWS, "board"),
    from: text,
    to: text,
    // The Task open in the detail dialog, as `<agentId>.<taskId>`.
    task: text,
  }),
  search: { middlewares: [stripSearchParams({ view: "board" })] },
  component: OrganizationTasksRoute,
  head: () => ({ meta: [{ title: "Tasks | Agent Barn" }] }),
});
