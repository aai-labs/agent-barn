import { createFileRoute } from "@tanstack/react-router";

import { ConnectionLinkPage } from "@/features/custom-api/components/connection-link-page";

/**
 * Outside /dashboard on purpose: the page an Agent links to from chat carries no app shell,
 * only the form. The root layout's providers still send a signed-out person to log in and back.
 */
function ConnectApiRoute() {
  const { agentId } = Route.useParams();
  return <ConnectionLinkPage agentId={agentId} />;
}

export const Route = createFileRoute("/_app/connect/$orgId/$agentId")({
  component: ConnectApiRoute,
  head: () => ({ meta: [{ title: "Connect an API | Agent Barn" }] }),
});
