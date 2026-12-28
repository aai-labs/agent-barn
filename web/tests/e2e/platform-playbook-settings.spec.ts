import { expect, test, type Page } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { AgentPlaybooksPage } from "../pages/agent-playbooks-page.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const PLAYBOOK_OPTIONS = [
  { value: "openrouter/openai/gpt-4.1-mini", label: "GPT-4.1 mini", connection: "OpenRouter" },
  { value: "anthropic/claude-haiku-4-5", label: "claude-haiku-4-5", connection: "Anthropic" },
];

test.use({ storageState: { cookies: [], origins: [] } });

async function platformAdmin(page: Page) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: { ...UserContext, is_platform_admin: true } });
  await data.users.interceptGetOrganizationsRequest();
  const settings = await data.playbooks.interceptPlatformSettings();
  await page.route("**/api/v1/platform/settings/playbooks/models", (route) =>
    route.fulfill({ contentType: "application/json", body: JSON.stringify(PLAYBOOK_OPTIONS) }),
  );
  return settings;
}

test("the Playbook model picker groups the models by connection", async ({ page }) => {
  await platformAdmin(page);
  const playbooks = new AgentPlaybooksPage(page);
  await playbooks.gotoPlatformSettings();

  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByRole("combobox", { name: "Playbook extraction model" }).click();

  await expect(page.getByRole("group", { name: "OpenRouter" }).getByRole("option")).toHaveText(["GPT-4.1 mini"]);
  await expect(page.getByRole("group", { name: "Anthropic" }).getByRole("option")).toHaveText(["claude-haiku-4-5"]);
});

test("saving another connection's Playbook model sends it", async ({ page }) => {
  const settings = await platformAdmin(page);
  const playbooks = new AgentPlaybooksPage(page);
  await playbooks.gotoPlatformSettings();

  await playbooks.choosePlatformModel("claude-haiku-4-5");

  await expect(page.getByRole("status")).toContainText("Playbook extraction model saved");
  expect(settings.writes).toEqual([{ model: "anthropic/claude-haiku-4-5" }]);
});
