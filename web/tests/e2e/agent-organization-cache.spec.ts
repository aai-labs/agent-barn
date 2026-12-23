import { expect, test } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { ORG_B_ID } from "../pages/data-support/organization-data-support.po";

/** Someone in both Organizations, so either address is one they may open. */
function memberOfBoth() {
  const [first] = UserContext.organization_users;
  const globex = {
    ...first,
    id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    organization_id: ORG_B_ID,
    organization: { ...first.organization, id: ORG_B_ID, name: "Globex" },
  };
  return { ...UserContext, organization_users: [first, globex] };
}

test.describe("An Agent cached under one Organization", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("is not shown at an address naming another Organization", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({ userContext: memberOfBoth() });
    await data.users.interceptGetOrganizationsRequest();
    await data.agents.interceptGetAgentRequest();
    await data.agents.interceptGetAgentTemplateRequest();
    await data.agents.interceptGetAgentHealthRequest();
    await data.agents.interceptGetConversationChannelsRequest();
    await data.agents.interceptGetAgentConfigurationRequest();
    await data.agents.interceptGetModelsRequest();
    // The other Organization has no such Agent.
    const asked = await data.agents.interceptGetAgentRequestIn(ORG_B_ID, MOCK_AGENT_ID, {
      status: 404,
      detail: "Agent not found",
    });
    const agentPage = new AgentDetailPage(page);

    await agentPage.goto(MOCK_AGENT_ID);
    await expect(agentPage.agentName("Maya")).toBeVisible();

    await agentPage.gotoWithinApp(ORG_B_ID, MOCK_AGENT_ID);

    await expect(page).toHaveURL(new RegExp(`/dashboard/${ORG_B_ID}/agents/${MOCK_AGENT_ID}$`));
    await expect(page.getByText("We couldn't load this agent")).toBeVisible();
    await expect(agentPage.agentName("Maya")).toHaveCount(0);
    expect(asked.length).toBeGreaterThan(0);
  });
});
