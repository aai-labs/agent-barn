import { Metadata } from "next";

import { SlackLinkConfirmPage } from "@/features/slack-links/components/slack-link-confirm-page";

export const metadata: Metadata = {
  title: "Link Slack | Agent Barn",
};

export default async function OrganizationSlackLinkPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = await params;
  return <SlackLinkConfirmPage key={orgId} organizationId={orgId} />;
}
