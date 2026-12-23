import { createFileRoute } from "@tanstack/react-router";

import { SlackLinkConfirmPage } from "@/features/slack-links/components/slack-link-confirm-page";

function OrganizationSlackLinkPage() {
  const { orgId } = Route.useParams();
  return <SlackLinkConfirmPage key={orgId} organizationId={orgId} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/slack-link")({
  component: OrganizationSlackLinkPage,
  head: () => ({ meta: [{ title: "Link Slack | Agent Barn" }] }),
});
