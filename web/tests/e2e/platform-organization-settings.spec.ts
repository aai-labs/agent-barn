import { expect, test, type Page } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";

const SETTINGS = "**/api/v1/platform/settings/organizations";
const DEFAULT_MODEL = "**/api/v1/platform/settings/default-model";
const DEFAULT_MODELS = "**/api/v1/platform/settings/default-model/models";
const GLM = "litellm/openrouter/z-ai/glm-5.2";
const SONNET = "litellm/anthropic/claude-sonnet-4-5";
const POOL = [
  { value: GLM, label: "GLM 5.2", connection: "OpenRouter" },
  { value: "litellm/openrouter/openai/gpt-4o", label: "GPT-4o", connection: "OpenRouter" },
  { value: SONNET, label: "claude-sonnet-4-5", connection: "Anthropic" },
];
const NO_LONGER_STORED = `${SONNET} is no longer one of Anthropic's models. Nothing was saved.`;

async function defaultModel(page: Page, refusal?: { status: number; detail: string }) {
  let current: Record<string, unknown> = { model: GLM, updated_at: null };
  const saved: unknown[] = [];
  await page.route(DEFAULT_MODELS, (route) => route.fulfill({ json: POOL }));
  await page.route(DEFAULT_MODEL, (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      saved.push(body);
      if (refusal) return route.fulfill({ status: refusal.status, json: { detail: refusal.detail } });
      current = { ...body, updated_at: "2026-12-01T10:00:00Z" };
    }
    return route.fulfill({ json: current });
  });
  return saved;
}

async function openOrganizations(page: Page) {
  await page.goto("/dashboard/platform/settings");
  await page.getByRole("complementary").getByRole("link", { name: "Organizations", exact: true }).click();
  return page.getByRole("region", { name: "Default model" });
}

async function platformAdmin(page: Page, initial: Record<string, unknown>) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  await data.platformMemory.intercept();
  await defaultModel(page);
  let current = initial;
  const saved: unknown[] = [];
  await page.route(SETTINGS, (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      saved.push(body);
      current = { ...current, ...body, updated_at: "2026-10-14T10:00:00Z" };
    }
    return route.fulfill({ json: current });
  });
  return saved;
}

test.describe("Platform · Organization settings", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("a Platform Administrator sets how many agents an organization may run by default", async ({ page }) => {
    const saved = await platformAdmin(page, { default_agent_limit: 10, default_bot_limit: 5, updated_at: null });
    await page.goto("/dashboard/platform/settings");
    await page.getByRole("complementary").getByRole("link", { name: "Organizations", exact: true }).click();
    const section = page.getByRole("region", { name: "Organization settings" });
    await expect(section).toContainText("10 agents");

    await section.getByRole("button", { name: "Edit" }).click();
    await page.getByLabel("Default agent limit").fill("3");
    await page.getByRole("button", { name: "Save", exact: true }).click();

    await expect(section.getByRole("status")).toContainText("Organization settings saved.");
    await expect(section).toContainText("3 agents");
    expect(saved).toEqual([{ default_agent_limit: 3 }]);
  });

  test("a Platform Administrator sets how many bots each agent may hold by default", async ({ page }) => {
    const saved = await platformAdmin(page, { default_agent_limit: 10, default_bot_limit: 5, updated_at: null });
    await page.goto("/dashboard/platform/settings");
    await page.getByRole("complementary").getByRole("link", { name: "Organizations", exact: true }).click();
    const section = page.getByRole("region", { name: "Organization settings" });
    await expect(section).toContainText("5 bots per agent");

    await section.getByRole("button", { name: "Edit" }).click();
    await page.getByLabel("Default bot limit").fill("8");
    await page.getByRole("button", { name: "Save", exact: true }).click();

    await expect(section.getByRole("status")).toContainText("Organization settings saved.");
    await expect(section).toContainText("8 bots per agent");
    expect(saved).toEqual([{ default_bot_limit: 8 }]);
  });

  for (const typed of ["-1", "2.5", "11", ""]) {
    test(`"${typed}" isn't a default bot limit`, async ({ page }) => {
      await platformAdmin(page, { default_agent_limit: 10, default_bot_limit: 5, updated_at: null });
      await page.goto("/dashboard/platform/settings");
      await page.getByRole("complementary").getByRole("link", { name: "Organizations", exact: true }).click();
      const section = page.getByRole("region", { name: "Organization settings" });
      await section.getByRole("button", { name: "Edit" }).click();

      await page.getByLabel("Default bot limit").fill(typed);

      await expect(section.getByText("Enter a whole number from 0 to 10.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
    });
  }

  for (const typed of ["0", "2.5", "1001", ""]) {
    test(`"${typed}" isn't a default agent limit`, async ({ page }) => {
      await platformAdmin(page, { default_agent_limit: 10, default_bot_limit: 5, updated_at: null });
      await page.goto("/dashboard/platform/settings");
      await page.getByRole("complementary").getByRole("link", { name: "Organizations", exact: true }).click();
      const section = page.getByRole("region", { name: "Organization settings" });
      await section.getByRole("button", { name: "Edit" }).click();

      await page.getByLabel("Default agent limit").fill(typed);

      await expect(section.getByText("Enter a whole number from 1 to 1,000.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
    });
  }

  test("the default model card names the model and that this deployment sets it", async ({ page }) => {
    await platformAdmin(page, { default_agent_limit: 10, default_bot_limit: 5, updated_at: null });
    const card = await openOrganizations(page);

    await expect(card.getByTestId("saved-default-model")).toHaveText("GLM 5.2");
    await expect(card).toContainText("This deployment");
  });

  test("the default model picker groups the models by connection", async ({ page }) => {
    await platformAdmin(page, { default_agent_limit: 10, default_bot_limit: 5, updated_at: null });
    const card = await openOrganizations(page);

    await card.getByRole("button", { name: "Edit" }).click();
    await page.getByRole("combobox", { name: "Default model" }).click();

    const openRouter = page.getByRole("group", { name: "OpenRouter" });
    const anthropic = page.getByRole("group", { name: "Anthropic" });
    await expect(openRouter.getByRole("option")).toHaveText(["GLM 5.2", "GPT-4o"]);
    await expect(anthropic.getByRole("option")).toHaveText(["claude-sonnet-4-5"]);
  });

  test("saving the default model sends it and says a Platform Administrator set it", async ({ page }) => {
    await platformAdmin(page, { default_agent_limit: 10, default_bot_limit: 5, updated_at: null });
    const saved = await defaultModel(page);
    const card = await openOrganizations(page);

    await card.getByRole("button", { name: "Edit" }).click();
    await page.getByRole("combobox", { name: "Default model" }).click();
    await page.getByRole("option", { name: "claude-sonnet-4-5" }).click();
    await card.getByRole("button", { name: "Save", exact: true }).click();

    await expect(card.getByRole("status")).toContainText("Default model saved.");
    await expect(card.getByTestId("saved-default-model")).toHaveText("claude-sonnet-4-5");
    await expect(card).toContainText("A Platform Administrator");
    expect(saved).toEqual([{ model: SONNET }]);
  });

  test("a refused default model save shows why", async ({ page }) => {
    await platformAdmin(page, { default_agent_limit: 10, default_bot_limit: 5, updated_at: null });
    await defaultModel(page, { status: 409, detail: NO_LONGER_STORED });
    const card = await openOrganizations(page);

    await card.getByRole("button", { name: "Edit" }).click();
    await page.getByRole("combobox", { name: "Default model" }).click();
    await page.getByRole("option", { name: "claude-sonnet-4-5" }).click();
    await card.getByRole("button", { name: "Save", exact: true }).click();

    await expect(card.getByRole("alert")).toHaveText(NO_LONGER_STORED);
  });
});
