import { expect, Page, test } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { DataSupport } from "../pages/data-support/data-support.po";

test.use({ storageState: { cookies: [], origins: [] } });

const SECTION = "/dashboard/platform/settings?section=idle-agents";

async function platformAdmin(page: Page, settings: { enabled?: boolean; maxIdleDays?: number } = {}) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: { ...UserContext, is_platform_admin: true } });
  await data.users.interceptGetOrganizationsRequest();
  const mock = await data.organizations.interceptPlatformIdleAutostop(settings);
  await page.goto(SECTION);
  return mock;
}

function card(page: Page) {
  return page.getByRole("region", { name: "Idle Agents" });
}

test("reports the deployment's setting until a Platform Administrator saves one", async ({ page }) => {
  await platformAdmin(page);

  await expect(page.getByRole("complementary").getByRole("link", { name: "Idle Agents", exact: true })).toBeVisible();
  await expect(card(page).getByText("Stopped after 7 days unused, at most")).toBeVisible();
  await expect(card(page).getByText("Choose up to 7 days, not turn it off")).toBeVisible();
  await expect(card(page).getByText("This deployment")).toBeVisible();
});

test("lowering the most days is confirmed with what it does to organizations, then saved", async ({ page }) => {
  const mock = await platformAdmin(page);

  await card(page).getByRole("button", { name: "Edit" }).click();
  await card(page).getByLabel("Stop after at most (days)").fill("3");
  await card(page).getByRole("button", { name: "Save" }).click();

  const dialog = page.getByRole("dialog", { name: "Stop idle Agents in every organization?" });
  await expect(dialog).toContainText("may choose a shorter time but not turn this off");
  await expect(dialog).toContainText("held to 3 days");
  expect(mock.requests).toHaveLength(0);
  await dialog.getByRole("button", { name: "Save" }).click();

  await expect(card(page).getByText("Stopped after 3 days unused, at most")).toBeVisible();
  await expect(card(page).getByText("A Platform Administrator")).toBeVisible();
  expect(mock.requests).toEqual([{ enabled: true, max_idle_days: 3 }]);
});

test("turned off, it is left to each organization", async ({ page }) => {
  const mock = await platformAdmin(page);

  await card(page).getByRole("button", { name: "Edit" }).click();
  await card(page).getByRole("checkbox", { name: "Stop Agents nobody is using, in every organization" }).click();
  await card(page).getByRole("button", { name: "Save" }).click();
  await page
    .getByRole("dialog", { name: "Let organizations keep idle Agents running?" })
    .getByRole("button", { name: "Save" })
    .click();

  await expect(card(page).getByText("Stopped only where an organization turns it on")).toBeVisible();
  expect(mock.requests).toEqual([{ enabled: false, max_idle_days: 7 }]);
});

test("a window past 90 days is refused before it is sent", async ({ page }) => {
  await platformAdmin(page);

  await card(page).getByRole("button", { name: "Edit" }).click();
  await card(page).getByLabel("Stop after at most (days)").fill("91");

  await expect(card(page).getByText(/whole number of days from 1 to 90/)).toBeVisible();
  await expect(card(page).getByRole("button", { name: "Save" })).toBeDisabled();
});
