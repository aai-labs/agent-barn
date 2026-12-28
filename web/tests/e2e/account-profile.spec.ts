import { expect, type Page, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";

const profile = (page: Page) => page.getByRole("region", { name: "Profile" });

test.describe("Account profile", () => {
  let data: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);

    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
  });

  test("Member changes their name and the account menu shows it", async ({ page }) => {
    const requests = await data.users.interceptUpdateProfileRequest();
    await page.goto("/dashboard/account");

    const name = profile(page).getByLabel(/^name$/i);
    await expect(name).toHaveValue("Grace Hopper");
    await expect(profile(page).getByRole("button", { name: /save name/i })).toBeDisabled();

    await name.fill("  Ada Lovelace  ");
    await profile(page)
      .getByRole("button", { name: /save name/i })
      .click();

    await expect(page.getByText(/name updated/i)).toBeVisible();
    expect(requests).toEqual([{ full_name: "Ada Lovelace" }]);
    await expect(page.getByTitle("Ada Lovelace")).toBeVisible();
    await expect(name).toHaveValue("Ada Lovelace");
  });

  test("Saving the same name with spaces around it leaves nothing to save", async ({ page }) => {
    const requests = await data.users.interceptUpdateProfileRequest();
    await page.goto("/dashboard/account");

    const name = profile(page).getByLabel(/^name$/i);
    await name.fill("Grace Hopper  ");
    await profile(page)
      .getByRole("button", { name: /save name/i })
      .click();

    await expect(page.getByText(/name updated/i)).toBeVisible();
    expect(requests).toEqual([{ full_name: "Grace Hopper" }]);
    await expect(name).toHaveValue("Grace Hopper");
    await expect(profile(page).getByRole("button", { name: /save name/i })).toBeDisabled();
  });

  test("A blank name is not sent", async ({ page }) => {
    const requests = await data.users.interceptUpdateProfileRequest();
    await page.goto("/dashboard/account");

    await profile(page)
      .getByLabel(/^name$/i)
      .fill("   ");
    await profile(page)
      .getByRole("button", { name: /save name/i })
      .click();

    await expect(page.getByText(/name is required/i)).toBeVisible();
    expect(requests).toEqual([]);
  });

  test("A failed save shows the error", async ({ page }) => {
    await data.users.interceptUpdateProfileRequest({ status: 500, detail: "Profile service down" });
    await page.goto("/dashboard/account");

    await profile(page)
      .getByLabel(/^name$/i)
      .fill("Ada Lovelace");
    await profile(page)
      .getByRole("button", { name: /save name/i })
      .click();

    await expect(page.getByText(/profile service down/i)).toBeVisible();
  });
});
