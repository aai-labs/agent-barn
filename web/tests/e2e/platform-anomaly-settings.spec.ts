import { expect, Page, test } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { DataSupport } from "../pages/data-support/data-support.po";

test.use({ storageState: { cookies: [], origins: [] } });

const SECTION = "/dashboard/platform/settings?section=unusual-activity";

async function platformAdmin(page: Page, { enabled = false }: { enabled?: boolean } = {}) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: { ...UserContext, is_platform_admin: true } });
  await data.users.interceptGetOrganizationsRequest();
  const mock = await data.anomalies.interceptPlatformSettings({ enabled });
  await page.goto(SECTION);
  return mock;
}

function toggle(page: Page) {
  return page
    .getByRole("region", { name: "Unusual activity settings" })
    .getByRole("switch", { name: "Check Agents for unusual activity" });
}

test("unusual activity checks are off for the platform until a Platform Administrator turns them on", async ({
  page,
}) => {
  const mock = await platformAdmin(page);

  await expect(
    page.getByRole("complementary").getByRole("link", { name: "Unusual activity", exact: true }),
  ).toBeVisible();
  await expect(toggle(page)).toHaveAttribute("aria-checked", "false");
  await toggle(page).click();

  const dialog = page.getByRole("dialog", { name: "Turn unusual activity checks on?" });
  await expect(dialog).toContainText("pays for what the checks spend");
  expect(mock.requests.filter((request) => request.method === "PUT")).toHaveLength(0);
  await dialog.getByRole("button", { name: "Turn on" }).click();

  await expect(toggle(page)).toHaveAttribute("aria-checked", "true");
  expect(mock.requests.find((request) => request.method === "PUT")?.body).toEqual({ enabled: true });
});

test("turning them off says what stops and what is kept", async ({ page }) => {
  const mock = await platformAdmin(page, { enabled: true });

  await toggle(page).click();
  const dialog = page.getByRole("dialog", { name: "Turn unusual activity checks off?" });
  await expect(dialog).toContainText("Agents already stopped stay stopped until released");
  await dialog.getByRole("button", { name: "Turn off" }).click();

  await expect(toggle(page)).toHaveAttribute("aria-checked", "false");
  expect(mock.requests.find((request) => request.method === "PUT")?.body).toEqual({ enabled: false });
});

test("leaving the confirmation changes nothing", async ({ page }) => {
  const mock = await platformAdmin(page);

  await toggle(page).click();
  await page.getByRole("dialog").getByRole("button", { name: "Cancel" }).click();

  await expect(toggle(page)).toHaveAttribute("aria-checked", "false");
  expect(mock.requests.filter((request) => request.method === "PUT")).toHaveLength(0);
});
