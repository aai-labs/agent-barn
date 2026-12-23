import { expect, test } from "@playwright/test";

import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { ORG_B_ID } from "../pages/data-support/organization-data-support.po";

test.describe("An Agent cached under one Organization", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("is not shown at an address naming another Organization", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    // Someone in both Organizations, so either address is one they may open.
    await data.users.interceptUserInTwoOrganizations(ORG_B_ID);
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
