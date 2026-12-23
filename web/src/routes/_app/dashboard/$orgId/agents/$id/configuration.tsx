import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { AGENT_CONFIGURATION_SECTIONS } from "@/features/agents/components/agent-configuration-utils";
import { flag, oneOfOr, text } from "@/shared/search";
import { AgentConfigurationPage } from "@/features/agents/components/agent-configuration-page";

function AgentConfigurationRoute() {
  const { id } = Route.useParams();
  return <AgentConfigurationPage agentId={id} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/configuration")({
  validateSearch: z.object({
    // Every section, not only the ones this viewer may open: the page narrows it once the
    // Agent has loaded, so a deep link like ?section=spend survives the first render.
    section: oneOfOr(
      AGENT_CONFIGURATION_SECTIONS.map((section) => section.key),
      "profile",
    ),
    // Opens the first channel's connect dialog, from a link that asked for it.
    connect: flag,
    // Webhooks: the open webhook.
    webhook: text,
  }),
  search: { middlewares: [stripSearchParams({ section: "profile", connect: false })] },
  component: AgentConfigurationRoute,
});
