/**
 * The AGENTS.md limit banner. It appears on the Agent detail page while a running
 * Agent's AGENTS.md is longer than its runtime reads whole, and links people who can
 * edit the Agent to its Template.
 */

import { expect, test } from "@playwright/test";

import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { AgentDetailPage } from "../pages/agent-detail-page.po";

const overLimitAgent = {
  ...mockAgent,
  status: "RUNNING",
  agents_md_over_limit: { characters: 41250, limit: 40000 },
};

test.describe("Agent AGENTS.md limit banner", () => {
  let agentDetailPage: AgentDetailPage;
  let dataSupport: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupport = new DataSupport(page);

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentTemplateRequest();
    await dataSupport.agents.interceptGetConversationChannelsRequest();
    await dataSupport.agents.interceptGetTemplatesRequest();
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.agents.interceptGetModelsRequest();
    await dataSupport.agents.interceptGetAgentHealthRequest();
  });

  test("stays hidden when AGENTS.md fits", async () => {
    await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "RUNNING" } });
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await expect(agentDetailPage.agentName("Maya")).toBeVisible();
    await expect(agentDetailPage.agentsMdLimitBanner()).toHaveCount(0);
  });

  test("names both sizes and links to the Template", async () => {
    await dataSupport.agents.interceptGetAgentRequest({ body: overLimitAgent });
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await expect(agentDetailPage.agentsMdLimitBanner()).toContainText(
      "Maya's AGENTS.md is 41,250 characters, but its runtime reads only 40,000.",
    );
    await expect(agentDetailPage.agentsMdLimitTemplateLink()).toHaveAttribute(
      "href",
      new RegExp(`/agents/${MOCK_AGENT_ID}/configuration\\?section=template$`),
    );
  });

  test("hides the Template link from people who cannot edit the Agent", async () => {
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...overLimitAgent, allowed_actions: mockAgentAllowedActions.filter((a) => a !== "agent.update") },
    });
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await expect(agentDetailPage.agentsMdLimitBanner()).toBeVisible();
    await expect(agentDetailPage.agentsMdLimitTemplateLink()).toHaveCount(0);
  });
});
