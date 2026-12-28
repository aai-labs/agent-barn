import { expect, test, type Page } from "@playwright/test";

import { MOCK_AGENT_ID, mockAgent } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { AgentDetailPage } from "../pages/agent-detail-page.po";

const DAY = 86_400_000;

test.describe("Agent page · idle autostop", () => {
  let agentPage: AgentDetailPage;
  let data: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentPage = new AgentDetailPage(page);
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.agents.interceptGetAgentTemplateRequest();
    await data.agents.interceptGetAgentHealthRequest();
    await data.agents.interceptGetConversationChannelsRequest();
    await data.agents.interceptGetTemplatesRequest();
    await data.agents.interceptGetAgentConfigurationRequest();
    await data.agents.interceptGetModelsRequest();
  });

  async function openOverview(page: Page) {
    await agentPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();
    return page.getByTestId("agent-about-overview");
  }

  test("the Overview says when a running Agent stops if nobody uses it, without a warning while that is far off", async ({
    page,
  }) => {
    await data.agents.interceptGetAgentRequest();
    await data.agents.interceptGetAgentIdleAutostopRequest({ stopsAfter: "2099-03-14T03:00:00Z" });

    const overview = await openOverview(page);

    await expect(overview).toContainText("Stops if unused");
    await expect(overview).toContainText("Mar 14, 2099");
    await expect(page.getByTestId("agent-idle-stop-banner")).toHaveCount(0);
  });

  test("warns on every section once the stop is under two days away", async ({ page }) => {
    await data.agents.interceptGetAgentRequest();
    await data.agents.interceptGetAgentIdleAutostopRequest({
      stopsAfter: new Date(Date.now() + DAY + 3 * 3_600_000).toISOString(),
    });

    await agentPage.goto(MOCK_AGENT_ID);

    const banner = page.getByTestId("agent-idle-stop-banner");
    await expect(banner).toContainText("Nobody has used Maya lately");
    await expect(banner).toContainText("unused for 7 days are stopped, so it will be stopped in 1 day");
    await expect(banner).toContainText("A message to it keeps it running");
  });

  test("an Agent past its window is said to stop at the next daily check", async ({ page }) => {
    await data.agents.interceptGetAgentRequest();
    await data.agents.interceptGetAgentIdleAutostopRequest({
      stopsAfter: new Date(Date.now() - 3_600_000).toISOString(),
    });

    await agentPage.goto(MOCK_AGENT_ID);

    await expect(page.getByTestId("agent-idle-stop-banner")).toContainText("stopped at the next daily check");
  });

  test("nothing is asked about a stopped Agent", async ({ page }) => {
    await data.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
    const requests = await data.agents.interceptGetAgentIdleAutostopRequest({ stopsAfter: "2099-03-14T03:00:00Z" });

    const overview = await openOverview(page);

    await expect(overview).toBeVisible();
    await expect(overview).not.toContainText("Stops if unused");
    expect(requests.count).toBe(0);
  });
});
