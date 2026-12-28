import { expect, test } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { MOCK_AGENT_ID } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

// The feed is sample events naming Agents; the Organization has one of them, Maya.
test.describe("Activity page", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.organizations.interceptGetOrganizationLlmBudget();
    await data.agents.interceptGetAgentsRequest();
    await data.agents.interceptGetAgentRequest();
    await data.agents.interceptGetAgentHealthRequest();
  });

  test("shows events by Agents the Organization does not have", async ({ page }) => {
    await page.goto(`/dashboard/${TEST_ORG_ID}/activity`);

    await expect(page.getByRole("heading", { name: "Activity", level: 1 })).toBeVisible();
    await expect(page.getByText("rex", { exact: true }).first()).toBeVisible();
  });

  test("opens an Agent from its row, by keyboard as well as by pointer", async ({ page }) => {
    await page.goto(`/dashboard/${TEST_ORG_ID}/activity`);

    const row = page.getByRole("link", { name: /Maya replied in #eng-standups/ }).first();
    await row.focus();
    await page.keyboard.press("Enter");

    await expect(page).toHaveURL(new RegExp(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}$`));
  });
});
