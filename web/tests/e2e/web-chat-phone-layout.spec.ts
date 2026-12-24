import { expect, test } from "@playwright/test";

import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID, mockAgent } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const PHONE_COMPOSER_MIN_WIDTH = 250;

test.describe("Web Chat on a phone", () => {
  test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 390, height: 844 }, hasTouch: true });
  let agentPage: AgentDetailPage;

  test.beforeEach(async ({ page }) => {
    const data = new DataSupport(page);
    agentPage = new AgentDetailPage(page);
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
    await data.agents.interceptWebChatHistory([]);
  });

  test("the chat takes the panel's width and the chat list opens in a sheet", async ({ page }) => {
    await agentPage.gotoChat(MOCK_AGENT_ID);

    await expect(agentPage.chatComposer()).toBeVisible();
    expect((await agentPage.chatComposer().boundingBox())?.width).toBeGreaterThan(PHONE_COMPOSER_MIN_WIDTH);
    await expect(page.getByRole("button", { name: "New chat" })).toBeHidden();

    await agentPage.openChatListSheet();
    const sheet = agentPage.chatListSheet();
    await expect(sheet.getByRole("button", { name: "New chat" })).toBeVisible();
    await expect(sheet.getByRole("button", { name: "Thread options" }).first()).toHaveCSS("opacity", "1");

    await sheet.getByRole("button", { name: /^Main chat/ }).click();
    await expect(sheet).toBeHidden();
    await expect(page).toHaveURL(/thread=main/);
  });

  test("the section menu lists the chats while Chat is open", async ({ page }) => {
    await agentPage.gotoChat(MOCK_AGENT_ID);
    const menu = page.getByRole("dialog", { name: /sections$/ });
    const openMenu = () => page.locator("header").getByRole("button", { name: /Chat/ }).click();

    await openMenu();
    await menu.getByRole("button", { name: /^Main chat/ }).click();
    await expect(menu).toBeHidden();
    await expect(page).toHaveURL(/thread=main/);

    await openMenu();
    await menu.getByRole("button", { name: "New chat" }).click();
    await expect(menu).toBeHidden();
    await expect(page).not.toHaveURL(/thread=main/);

    await agentPage.goto(MOCK_AGENT_ID);
    await page
      .locator("header")
      .getByRole("button", { name: /Overview/ })
      .click();
    await expect(menu.getByRole("link", { name: "Chat", exact: true })).toBeVisible();
    await expect(menu.getByRole("button", { name: "New chat" })).toHaveCount(0);
  });
});
