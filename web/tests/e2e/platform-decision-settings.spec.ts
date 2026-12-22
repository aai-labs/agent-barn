import { expect, Page, test } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { DataSupport } from "../pages/data-support/data-support.po";
import { JEV, LUNA } from "../pages/data-support/decision-data-support.po";
import { PlatformDecisionSettingsPage } from "../pages/platform-decision-settings-page.po";

const NOT_RUNNING = `Decisions are not running. ${JEV}'s provider has no key, has platform features off, or no longer offers it. Choose another model.`;
const NO_MODELS =
  "Decisions are not running, and no provider offers decision models. Save an OpenRouter key, or turn on platform features for a provider whose stored models support decisions.";

test.use({ storageState: { cookies: [], origins: [] } });

async function platformAdmin(
  page: Page,
  options: { available?: boolean; options?: { value: string; label: string; connection: string }[] } = {},
) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: { ...UserContext, is_platform_admin: true } });
  await data.users.interceptGetOrganizationsRequest();
  return data.decisions.interceptPlatformSettings(options);
}

test("a Platform Administrator chooses the decision model", async ({ page }) => {
  const settings = await platformAdmin(page);
  const decisions = new PlatformDecisionSettingsPage(page);
  await decisions.goto();

  await expect(decisions.tab()).toBeVisible();
  await expect(decisions.modelSummary()).toContainText("TypeSafe: Jev 1.14");
  await decisions.chooseModel("gpt-6-luna");

  await expect(page.getByRole("status")).toContainText("Decision model saved");
  expect(settings.writes).toEqual([{ model: LUNA }]);
});

test("the decision model picker groups the models by connection", async ({ page }) => {
  await platformAdmin(page);
  const decisions = new PlatformDecisionSettingsPage(page);
  await decisions.goto();

  await decisions.openPicker();

  await expect(page.getByRole("group", { name: "OpenRouter" }).getByRole("option")).toHaveText(["TypeSafe: Jev 1.14"]);
  await expect(page.getByRole("group", { name: "OpenAI" }).getByRole("option")).toHaveText(["gpt-6-luna"]);
});

test("a warning says decisions are not running while the model can't run, until another is saved", async ({
  page,
}) => {
  await platformAdmin(page, { available: false });
  const decisions = new PlatformDecisionSettingsPage(page);
  await decisions.goto();

  await expect(decisions.warning()).toHaveText(NOT_RUNNING);
  await decisions.chooseModel("gpt-6-luna");

  await expect(page.getByRole("status")).toContainText("Decision model saved");
  await expect(decisions.warning()).toHaveCount(0);
});

test("no warning is shown while the model can run", async ({ page }) => {
  await platformAdmin(page);
  const decisions = new PlatformDecisionSettingsPage(page);
  await decisions.goto();

  await expect(decisions.modelSummary()).toContainText("TypeSafe: Jev 1.14");
  await expect(decisions.warning()).toHaveCount(0);
});

test("the warning says no provider offers decision models while there are none to choose", async ({ page }) => {
  await platformAdmin(page, { available: false, options: [] });
  const decisions = new PlatformDecisionSettingsPage(page);
  await decisions.goto();

  await expect(decisions.warning()).toHaveText(NO_MODELS);
});
