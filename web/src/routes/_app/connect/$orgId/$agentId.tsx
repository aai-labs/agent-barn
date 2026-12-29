import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { text } from "@/shared/search";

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
  // The connection to replace the credential of, or the name and address of one to add.
  validateSearch: z.object({ connection: text, name: text, base_url: text }),
  component: ConnectApiRoute,
  head: () => ({ meta: [{ title: "Connect an API | Agent Barn" }] }),
});
