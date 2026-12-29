import { linkOptions } from "@tanstack/react-router";

import type { AgentPageTab } from "./agent-page-tabs";
import type { AgentConfigurationSectionKey } from "./components/agent-configuration-utils";

/** An Agent's page, on one of its tabs when `tab` is given. */
export function agentLink(orgId: string, id: string, tab?: AgentPageTab) {
  return linkOptions({ to: "/dashboard/$orgId/agents/$id", params: { orgId, id }, search: { tab } });
}

/** An Agent's configuration, on one section; `connect` opens the first channel's connect dialog. */
export function agentConfigurationLink(
  orgId: string,
  id: string,
  section?: AgentConfigurationSectionKey,
  options?: { connect?: boolean },
) {
  return linkOptions({
    to: "/dashboard/$orgId/agents/$id/configuration",
    params: { orgId, id },
    search: { section, connect: options?.connect },
  });
}
