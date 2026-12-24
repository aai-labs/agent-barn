import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { oneOf, oneOfOr, page, text } from "@/shared/search";

import { WorkflowsPage } from "@/features/workflows/components/workflows-page";

function OrganizationWorkflowsPage() {
  const { orgId } = Route.useParams();
  return <WorkflowsPage key={orgId} organizationId={orgId} />;
}

/** What a clean address means. A value equal to its default is left out of the address. */
const DEFAULTS = {
  workflowsTab: "runs",
  workflowFilter: "all",
  workflowPage: 1,
  workflowRunPage: 1,
  workflowActivePage: 1,
  workflowVersionPage: 1,
} as const;

export const Route = createFileRoute("/_app/dashboard/$orgId/workflows")({
  validateSearch: z.object({
    // What is open: a saved workflow, a run, or a proposal an Agent made in chat.
    workflow: text,
    workflowRun: text,
    workflowProposal: text,
    // The landing: runs (with approvals waiting) or saved workflows.
    workflowsTab: oneOfOr(["runs", "workflows"], DEFAULTS.workflowsTab),
    // A saved workflow's views: its latest version, its version history, and its runs.
    // Kept in the address even when it is the first one, so Back steps between them.
    workflowView: oneOf(["overview", "history", "runs"]),
    // Which saved workflows the list shows.
    workflowFilter: oneOfOr(["all", "mine", "archived"], DEFAULTS.workflowFilter),
    workflowPage: page,
    workflowRunPage: page,
    workflowActivePage: page,
    workflowVersionPage: page,
    // The Agent a link asked to run as, such as "Run a workflow" on an Agent's page.
    agent: text,
  }),
  search: { middlewares: [stripSearchParams(DEFAULTS)] },
  component: OrganizationWorkflowsPage,
  head: () => ({ meta: [{ title: "Workflows | Agent Barn" }] }),
});
