import { Metadata } from "next";

import { ConnectionLinkPage } from "@/features/custom-api/components/connection-link-page";

export const metadata: Metadata = {
  title: "Connect an API | Agent Barn",
};

export default async function AgentCustomApiConnectionRoute({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ConnectionLinkPage agentId={id} />;
}
