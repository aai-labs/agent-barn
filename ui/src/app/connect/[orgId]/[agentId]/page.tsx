import { Metadata } from "next";

import { ConnectionLinkPage } from "@/features/custom-api/components/connection-link-page";

export const metadata: Metadata = {
  title: "Connect an API | Agent Barn",
};

/**
 * Outside /dashboard on purpose: the page an Agent links to from chat carries no app shell,
 * only the form. The root layout's providers still send a signed-out person to log in and back.
 */
export default async function ConnectApiRoute({ params }: { params: Promise<{ agentId: string }> }) {
  const { agentId } = await params;
  return <ConnectionLinkPage agentId={agentId} />;
}
