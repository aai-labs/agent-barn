import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { AGENT_PAGE_TABS, DEFAULT_AGENT_TAB } from "@/features/agents/agent-page-tabs";
import { AgentDetailPage } from "@/features/agents/components/agent-detail-page";
import { agentQuery } from "@/features/agents/hooks/use-agent";
import { MAIN_THREAD_ID, webChatHistoryQuery } from "@/features/agents/hooks/use-web-chat";
import { webChatThreadQuery } from "@/features/agents/hooks/use-web-chat-threads";
import { REVIEW_PARAM_CHOICES } from "@/features/anomalies/utils";
import { COST_SEARCH_DEFAULTS, costSearch } from "@/features/costs/search";
import { DEFAULT_USAGE_RANGE, RESOURCE_USAGE_RANGE_VALUES } from "@/features/resource-usage/utils";
import { TASK_STATUSES, TASK_VIEWS } from "@/features/tasks/utils";
import { warm, warmPaged } from "@/shared/query-client";
import { oneOf, oneOfOr, page, text } from "@/shared/search";

function AgentPage() {
  const { id } = Route.useParams();
  return <AgentDetailPage agentId={id} />;
}

/** What a clean address means. A value equal to its default is left out of the address. */
const DEFAULTS = {
  tab: DEFAULT_AGENT_TAB,
  range: DEFAULT_USAGE_RANGE,
  taskView: "board",
  workflowRunPage: 1,
  ...COST_SEARCH_DEFAULTS,
} as const;

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/")({
  // One address for the whole Agent page: the open section, and what each section keeps
  // so that a reload or a shared link shows the same thing.
  validateSearch: z.object({
    tab: oneOfOr(AGENT_PAGE_TABS, DEFAULTS.tab),
    // Chat: the open thread.
    thread: text,
    // Conversations: the open channel, as `<connectionId>:<channelId>`.
    channel: text,
    // Resource usage: the time range.
    range: oneOfOr(RESOURCE_USAGE_RANGE_VALUES, DEFAULTS.range),
    // Workflows: the open run, and the page of the runs list.
    workflowRun: text,
    workflowRunPage: page,
    // Tasks: the open Task (`<agentId>.<taskId>`), the view and its filters.
    task: text,
    taskView: oneOfOr(TASK_VIEWS, DEFAULTS.taskView),
    taskStatus: oneOf(TASK_STATUSES),
    taskFrom: text,
    taskTo: text,
    // Unusual activity: which reviews are listed.
    anomalyStatus: oneOf(REVIEW_PARAM_CHOICES),
    // Costs and Activity: the window, the filters, and the slice Activity is narrowed to.
    ...costSearch,
    trigger: text,
    focusFrom: text,
    focusTo: text,
  }),
  search: { middlewares: [stripSearchParams(DEFAULTS)] },
  loaderDeps: ({ search }) => ({ tab: search.tab, thread: search.thread }),
  loader: ({ context, params, deps }) => {
    const orgApiBase = `/api/v1/organizations/${params.orgId}`;
    warm(context.queryClient, agentQuery(params.orgId, params.id));
    if (deps.tab !== "chat") return;
    // Chat reads the open chat's details, then its messages. Starting both here turns
    // that chain into one round trip. With no chat named, it is the main one.
    const threadId = deps.thread ?? MAIN_THREAD_ID;
    warm(context.queryClient, webChatThreadQuery(orgApiBase, params.id, threadId));
    warmPaged(context.queryClient, webChatHistoryQuery(`${orgApiBase}/agents/${params.id}`, params.id, threadId));
  },
  component: AgentPage,
});
