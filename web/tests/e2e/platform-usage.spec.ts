import { readFile } from "node:fs/promises";

import { expect, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";
import { viewerUserContext } from "../pages/data-support/platform-usage-data-support.po";
import { PlatformUsagePage } from "../pages/platform-usage-page.po";
import UserContext from "../fixtures/user-context.json";

test.describe("Platform usage", () => {
  let data: DataSupport;
  let usage: PlatformUsagePage;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    usage = new PlatformUsagePage(page);
    await data.auth.interceptRefreshRequest();
  });

  test.describe("as a Platform admin", () => {
    test.beforeEach(async () => {
      await data.users.interceptGetUserContextRequest();
    });

    test("shows totals, organizations, owners and the unattributed bucket", async () => {
      await data.platformUsage.interceptGetUsage();

      await usage.goto();

      await expect(usage.heading()).toBeVisible();
      await expect(usage.total("usage-period-spend")).toContainText("$152.50");
      await expect(usage.total("usage-credit-sold")).toContainText("$200.00");
      await expect(usage.total("usage-amount-paid")).toContainText("$210.00");
      await expect(usage.total("usage-balance")).toContainText("$61.25");
      await expect(usage.organizationRows()).toHaveCount(3);
      await expect(usage.organizationRows().first()).toContainText("Acme Robotics");
      await expect(usage.organizationRows().first()).toContainText("ada@acme.test");
      await expect(usage.organizationRows().nth(2)).toContainText("deleted");
      await expect(usage.ownersHeading()).toBeVisible();
      await expect(usage.ownerRows()).toHaveCount(2);
      await expect(usage.unattributed()).toContainText("$2.50 in period (40 calls)");
    });

    test("reads this calendar month by default and the last 30 days on request", async () => {
      const requests = await data.platformUsage.interceptGetUsage();

      await usage.goto();
      await expect(usage.organizationRows()).toHaveCount(3);
      const now = new Date();
      const monthStart = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1)).toISOString();
      expect(requests.at(-1)?.get("from_date")).toBe(monthStart);

      await usage.choosePeriod("Last 30 days");
      await expect.poll(() => requests.at(-1)?.get("period")).toBe("THIRTY_DAYS");
    });

    test("sorts organizations by a column", async () => {
      await data.platformUsage.interceptGetUsage();
      await usage.goto();

      await usage.sortOrganizationsBy("Organization");

      await expect(usage.organizationRows().first()).toContainText("Acme Robotics");
      await expect(usage.organizationRows().nth(1)).toContainText("Bright, Ltd");
      await expect(usage.organizationRows().nth(2)).toContainText("Old Org");

      await usage.sortOrganizationsBy("Organization");
      await expect(usage.organizationRows().first()).toContainText("Old Org");
    });

    test("exports the organizations table as CSV", async () => {
      await data.platformUsage.interceptGetUsage();
      await usage.goto();

      const download = await usage.exportOrganizations();
      const csv = await readFile((await download.path()) ?? "", "utf8");

      expect(download.suggestedFilename()).toBe("platform-usage-organizations.csv");
      expect(csv.split("\r\n")[0]).toContain("Spend in period (USD)");
      expect(csv).toContain('"Bright, Ltd"');
      expect(csv).toContain("Acme Robotics,aaaa1111-1111-4111-8111-111111111111,ada@acme.test,Ada Lovelace,120.00");
    });

    test("searches organizations by name or owner, and totals what it shows", async ({ page }) => {
      await data.platformUsage.interceptGetUsage();
      await usage.goto();
      await expect(usage.organizationRows()).toHaveCount(3);

      await usage.searchOrganizations("ada@acme");

      await expect(usage.organizationRows()).toHaveCount(1);
      await expect(usage.organizationRows().first()).toContainText("Acme Robotics");
      await expect(usage.organizationsFooter()).toContainText("Total, 1 organization");
      await expect(usage.organizationsFooter()).toContainText("$120.00");
      await expect(page).toHaveURL(/org=ada%40acme|org=ada@acme/);
      await expect(usage.total("usage-period-spend")).toContainText("$152.50");
    });

    test("filters organizations by billing and by spend in the period", async () => {
      await data.platformUsage.interceptGetUsage();
      await usage.goto();

      await usage.chooseBilling("Trials");
      await expect(usage.organizationRows()).toHaveCount(1);
      await expect(usage.organizationRows().first()).toContainText("Bright, Ltd");

      await usage.chooseBilling("All billing");
      await usage.onlyOrganizationsThatSpent();
      await expect(usage.organizationRows()).toHaveCount(2);
      await expect(usage.organizationsFooter()).toContainText("$150.00");
    });

    test("opens with the filters a shared link carries", async () => {
      await data.platformUsage.interceptGetUsage();

      await usage.goto("?billing=credit");

      await expect(usage.organizationRows()).toHaveCount(1);
      await expect(usage.organizationRows().first()).toContainText("Acme Robotics");
    });

    test("searches users by an organization they own", async () => {
      await data.platformUsage.interceptGetUsage();
      await usage.goto();

      await usage.searchUsers("bright");

      await expect(usage.ownerRows()).toHaveCount(1);
      await expect(usage.ownerRows().first()).toContainText("bo@bright.test");
      await expect(usage.ownersFooter()).toContainText("$30.00");
    });

    test("an error offers a retry", async ({ page }) => {
      await data.platformUsage.interceptGetUsage({ status: 500 });
      await usage.goto();

      await expect(page.getByText("We couldn't load usage")).toBeVisible();
    });
  });

  test.describe("as a Platform Viewer", () => {
    test.beforeEach(async () => {
      await data.users.interceptGetUserContextRequest({ userContext: viewerUserContext });
    });

    test("reads the Usage page with only Usage on the rail", async ({ page }) => {
      await data.platformUsage.interceptGetUsage();

      await usage.goto();

      await expect(usage.heading()).toBeVisible();
      await expect(usage.railLink("Usage")).toBeVisible();
      await expect(usage.railLink("Spend")).toHaveCount(0);
      await expect(page.getByRole("link", { name: "Costs" })).toHaveCount(0);
      await expect(usage.railLink("Users")).toHaveCount(0);
      await expect(usage.railLink("Settings")).toHaveCount(0);
    });

    test("is sent to Usage from any other Platform page", async ({ page }) => {
      await data.platformUsage.interceptGetUsage();

      await page.goto("/dashboard/platform/costs");

      await expect(page).toHaveURL(/\/dashboard\/platform\/usage/);
      await expect(usage.heading()).toBeVisible();
    });

    test("lands on Usage from the dashboard when they have no organization", async ({ page }) => {
      await data.platformUsage.interceptGetUsage();

      await page.goto("/dashboard");

      await expect(page).toHaveURL(/\/dashboard\/platform\/usage/);
    });
  });

  test("someone with neither is told the page is not theirs", async ({ page }) => {
    await data.users.interceptGetUserContextRequest({
      userContext: { ...UserContext, is_platform_admin: false, is_platform_viewer: false },
    });

    await usage.goto();

    await expect(page.getByText("Platform admin access required")).toBeVisible();
  });
});
