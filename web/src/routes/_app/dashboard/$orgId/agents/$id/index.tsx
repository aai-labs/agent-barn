import { createFileRoute } from "@tanstack/react-router";
import { agentQuery } from "@/features/agents/hooks/use-agent";
import { MAIN_THREAD_ID, webChatHistoryQuery } from "@/features/agents/hooks/use-web-chat";
import { webChatThreadQuery } from "@/features/agents/hooks/use-web-chat-threads";
import { warm, warmPaged } from "@/shared/query-client";
import { AgentDetailPage } from "@/features/agents/components/agent-detail-page";

function AgentPage() {
  const { id } = Route.useParams();
  return <AgentDetailPage agentId={id} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/")({
  loaderDeps: ({ search }) => {
    const { tab, thread } = search as { tab?: string; thread?: string };
    return { tab, thread };
  },
  loader: ({ context, params, deps }) => {
    const orgApiBase = `/api/v1/organizations/${params.orgId}`;
    warm(context.queryClient, agentQuery(orgApiBase, params.id));
    if (deps.tab !== "chat") return;
    // Chat reads the open chat's details, then its messages. Starting both here turns
    // that chain into one round trip. With no chat named, it is the main one.
    const threadId = deps.thread ?? MAIN_THREAD_ID;
    warm(context.queryClient, webChatThreadQuery(orgApiBase, params.id, threadId));
    warmPaged(context.queryClient, webChatHistoryQuery(orgApiBase, params.id, threadId));
  },
  component: AgentPage,
});
