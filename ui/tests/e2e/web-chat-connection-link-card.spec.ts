import { expect, test } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID, mockAgent } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const OTHER_ORG_ID = "99999999-9999-4999-8999-999999999999";
const OTHER_AGENT_ID = "44444444-4444-4444-8444-444444444444";
const PATH = `/connect/${TEST_ORG_ID}/${MOCK_AGENT_ID}`;

function agentSays(content: string, id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc") {
  return {
    id,
    direction: "OUTBOUND",
    content,
    occurred_at: "2026-12-10T10:00:00Z",
    delivery_status: "SUCCEEDED",
    cancel_requested_at: null,
    approval: null,
    error_message: null,
  };
}

test.describe("Web Chat connection link card", () => {
  test.use({ storageState: { cookies: [], origins: [] } });
  let data: DataSupport;
  let origin: string;

  test.beforeEach(async ({ page, baseURL }) => {
    origin = new URL(baseURL!).origin;
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.agents.interceptGetAgentRequest({ body: mockAgent });
    await data.agents.interceptGetAgentsRequest();
    await data.agents.interceptGetAgentTemplateRequest();
    await data.agents.interceptGetAgentHealthRequest();
    await data.agents.interceptGetConversationChannelsRequest();
    await data.agents.interceptGetTemplatesRequest();
    await data.agents.interceptGetAgentConfigurationRequest();
    await data.agents.interceptGetModelsRequest();
  });

  test("a link to add a connection shows as a card with the service, its base URL and an Add key button", async ({
    page,
  }) => {
    await data.agents.interceptWebChatHistory([
      agentSays(
        `Add your FreeAPI key here, in Agent Barn; never paste it in chat:\n\n${origin}${PATH}?name=FreeAPI&base_url=https%3A%2F%2Fapi.freeapi.so`,
      ),
    ]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    const card = page.getByRole("region", { name: "Connect FreeAPI" });
    await expect(card).toBeVisible();
    await expect(card.getByText("FreeAPI", { exact: true })).toBeVisible();
    await expect(card.getByText("https://api.freeapi.so")).toBeVisible();
    await expect(card.getByText("You enter the key in Agent Barn, never in this chat.")).toBeVisible();
    const button = card.getByRole("link", { name: "Add key" });
    await expect(button).toHaveAttribute("href", `${PATH}?name=FreeAPI&base_url=https%3A%2F%2Fapi.freeapi.so`);
    await expect(button).toHaveAttribute("target", "_blank");
    // The message still reads as the Agent wrote it.
    await expect(page.getByText("Add your FreeAPI key here")).toBeVisible();
    await card.screenshot({ path: test.info().outputPath("connection-link-card.png") });
    await page.screenshot({ path: test.info().outputPath("connection-link-card-desktop.png") });
  });

  test("a link without a name still makes a card that opens the page", async ({ page }) => {
    await data.agents.interceptWebChatHistory([agentSays(`Add the connection here:\n\n${origin}${PATH}`)]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    const card = page.getByRole("region", { name: "Connect an API" });
    await expect(card.getByRole("link", { name: "Add key" })).toHaveAttribute("href", PATH);
  });

  test("a replace link is labelled Replace key", async ({ page }) => {
    await data.agents.interceptWebChatHistory([
      agentSays(`Replace the key here:\n\n${origin}${PATH}?connection=inventory-api`),
    ]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    const card = page.getByRole("region", { name: "Replace the inventory-api key" });
    await expect(card.getByRole("link", { name: "Replace key" })).toHaveAttribute(
      "href",
      `${PATH}?connection=inventory-api`,
    );
    await expect(card.getByRole("link", { name: "Add key" })).toHaveCount(0);
  });

  test("the card carries nothing but the connection's name, base URL or ID", async ({ page }) => {
    await data.agents.interceptWebChatHistory([
      agentSays(
        `${origin}${PATH}?name=Billing&base_url=https%3A%2F%2Fuser%3Asecret-pass%40api.billing.test%2Fv1&token=sk-should-not-travel`,
      ),
    ]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    const card = page.getByRole("region", { name: "Connect Billing" });
    await expect(card.getByText("https://api.billing.test/v1")).toBeVisible();
    await expect(card).not.toContainText("secret-pass");
    await expect(card).not.toContainText("sk-should-not-travel");
    await expect(card.getByRole("link", { name: "Add key" })).toHaveAttribute(
      "href",
      `${PATH}?name=Billing&base_url=https%3A%2F%2Fapi.billing.test%2Fv1`,
    );
  });

  test("links to another Agent, Organization or host stay plain links", async ({ page }) => {
    const elsewhere = [
      `${origin}/connect/${TEST_ORG_ID}/${OTHER_AGENT_ID}?name=Other`,
      `${origin}/connect/${OTHER_ORG_ID}/${MOCK_AGENT_ID}?name=Other`,
      `https://elsewhere.example.com${PATH}?name=Other`,
    ];
    await data.agents.interceptWebChatHistory(
      elsewhere.map((link, index) => agentSays(link, `cccccccc-cccc-4ccc-8ccc-cccccccccc0${index}`)),
    );
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    for (const link of elsewhere) await expect(page.getByText(link)).toBeVisible();
    await expect(page.getByRole("region", { name: /^(Connect|Replace)/ })).toHaveCount(0);
  });

  test("replies without a connection link render as before", async ({ page }) => {
    await data.agents.interceptWebChatHistory([agentSays("All set. The report is attached.")]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await expect(page.getByText("All set. The report is attached.")).toBeVisible();
    await expect(page.getByRole("region", { name: /^(Connect|Replace)/ })).toHaveCount(0);
  });

  test("fits a phone without sideways scrolling", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await data.agents.interceptWebChatHistory([
      agentSays(
        `Add your key here:\n\n${origin}${PATH}?name=Inventory%20management%20service&base_url=https%3A%2F%2Finventory.internal.example.com%2Fapi%2Fv2`,
      ),
    ]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    const card = page.getByRole("region", { name: "Connect Inventory management service" });
    await expect(card.getByRole("link", { name: "Add key" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await card.evaluate((element) => element.scrollIntoView({ block: "center" }));
    await page.screenshot({ path: test.info().outputPath("connection-link-card-phone.png") });
  });
});
