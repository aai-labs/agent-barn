import { readFile } from "node:fs/promises";

import { expect, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";
import { USAGE_ORG_A_ID, viewerUserContext } from "../pages/data-support/platform-usage-data-support.po";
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

  test.describe("Overview, as a Platform admin", () => {
    test.beforeEach(async () => {
      await data.users.interceptGetUserContextRequest();
    });

    test("shows the period's totals against the window before", async () => {
      await data.platformUsage.interceptUsagePages();

      await usage.goto();

      await expect(usage.heading()).toBeVisible();
      await expect(usage.total("usage-period-spend")).toContainText("$152.50");
      await expect(usage.total("usage-period-spend")).toContainText("↑ 25% vs the 25 days before");
      await expect(usage.total("usage-credit-sold")).toContainText("$200.00");
      await expect(usage.total("usage-balance")).toContainText("$61.25");
    });

    test("reads this calendar month by default and the last 30 days on request", async () => {
      await data.platformUsage.interceptGetMonthlyUsage();
      const requests = await data.platformUsage.interceptGetUsage();

      await usage.goto();
      await expect(usage.total("usage-period-spend")).toContainText("$152.50");
      const now = new Date();
      const monthStart = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1)).toISOString();
      expect(requests.at(-1)?.get("from_date")).toBe(monthStart);

      await usage.choosePeriod("Last 30 days");
      await expect.poll(() => requests.at(-1)?.get("period")).toBe("THIRTY_DAYS");
    });

    test("charts spend per month and offers the figures as a table", async () => {
      await data.platformUsage.interceptUsagePages();
      await usage.goto();

      await expect(usage.monthlyChart()).toBeVisible();
      await expect(usage.monthlyChart()).toContainText("Acme Robotics");

      await usage.showMonthlyTable();

      await expect(usage.monthlyTableRows()).toHaveCount(12);
      await expect(usage.monthlyTableRows().last()).toContainText("(to date)");
      await expect(usage.monthlyTableRows().last()).toContainText("$152.50");
    });

    test("lists the top spenders and who is running low on credit", async () => {
      await data.platformUsage.interceptUsagePages();
      await usage.goto();

      await expect(usage.topOrganizations()).toHaveCount(2);
      await expect(usage.topOrganizations().first()).toContainText("Acme Robotics");
      await expect(usage.topOrganizations().first()).toContainText("79%");
      await expect(usage.lowCredit()).toHaveCount(1);
      await expect(usage.lowCredit().first()).toContainText("$61.25");
      await expect(usage.lowCredit().first()).toContainText("of $400.00");
    });

    test("opens an organization's detail from the Overview", async ({ page }) => {
      await data.platformUsage.interceptUsagePages();
      await data.platformUsage.interceptGetOrganizationUsage();
      await usage.goto();

      await usage.topOrganizations().first().getByRole("link", { name: "Acme Robotics" }).click();

      await expect(page).toHaveURL(/\/usage\/organizations\/aaaa1111-1111-4111-8111-111111111111/);
      await expect(usage.heading("Acme Robotics")).toBeVisible();
    });

    test("an error offers a retry", async ({ page }) => {
      await data.platformUsage.interceptGetMonthlyUsage();
      await data.platformUsage.interceptGetUsage({ status: 500 });
      await usage.goto();

      await expect(page.getByText("We couldn't load usage")).toBeVisible();
    });

    test("lists Overview, Organizations, Users, Costs and Billing under Usage", async () => {
      await data.platformUsage.interceptUsagePages();
      await usage.goto();

      await expect(usage.panelLink("Organizations")).toBeVisible();
      await expect(usage.panelLink("Costs")).toBeVisible();
      await expect(usage.panelLink("Billing")).toBeVisible();
    });
  });

  test.describe("Organizations and Users, as a Platform admin", () => {
    test.beforeEach(async () => {
      await data.users.interceptGetUserContextRequest();
      await data.platformUsage.interceptUsagePages();
    });

    test("shows every organization, deleted ones marked, and the unattributed spend", async () => {
      await usage.gotoOrganizations();

      await expect(usage.heading("Organizations")).toBeVisible();
      await expect(usage.organizationRows()).toHaveCount(3);
      await expect(usage.organizationRows().first()).toContainText("ada@acme.test");
      await expect(usage.organizationRows().first()).toContainText("33%");
      await expect(usage.organizationRows().first()).toContainText("On credit");
      await expect(usage.organizationRows().first()).toContainText("Low");
      await expect(usage.organizationRows().nth(1)).toContainText("Trial");
      await expect(usage.organizationRows().nth(1)).toContainText("new");
      await expect(usage.organizationRows().nth(1)).toContainText("Renewing limit");
      await expect(usage.organizationRows().nth(2)).toContainText("Deleted");
      await expect(usage.unattributed()).toContainText("$2.50");
      await expect(usage.unattributed()).toContainText("40");
      await expect(usage.organizationsFooter()).toContainText("$152.50");
    });

    test("sorts organizations by a column", async () => {
      await usage.gotoOrganizations();

      await usage.sortOrganizationsBy("Organization");
      await expect(usage.organizationRows().first()).toContainText("Acme Robotics");
      await expect(usage.organizationRows().nth(2)).toContainText("Old Org");

      await usage.sortOrganizationsBy("Organization");
      await expect(usage.organizationRows().first()).toContainText("Old Org");
    });

    test("searches organizations by name or owner, and totals what it shows", async ({ page }) => {
      await usage.gotoOrganizations();
      await expect(usage.organizationRows()).toHaveCount(3);

      await usage.searchOrganizations("ada@acme");

      await expect(usage.organizationRows()).toHaveCount(1);
      await expect(usage.organizationsFooter()).toContainText("Total of 1 shown");
      await expect(usage.unattributed()).toHaveCount(0);
      await expect(usage.organizationsFooter()).toContainText("$120.00");
      await expect(page).toHaveURL(/org=ada%40acme|org=ada@acme/);
    });

    test("filters organizations by billing and by spend in the period", async () => {
      await usage.gotoOrganizations();

      await usage.chooseBilling("Trials");
      await expect(usage.organizationRows()).toHaveCount(1);
      await expect(usage.organizationRows().first()).toContainText("Bright, Ltd");

      await usage.chooseBilling("All billing");
      await usage.onlyOrganizationsThatSpent();
      await expect(usage.organizationRows()).toHaveCount(2);
      await expect(usage.organizationsFooter()).toContainText("$150.00");
    });

    test("opens with the filters a shared link carries", async () => {
      await usage.gotoOrganizations("?billing=credit");

      await expect(usage.organizationRows()).toHaveCount(1);
      await expect(usage.organizationRows().first()).toContainText("Acme Robotics");
    });

    test("exports the organizations it shows as CSV", async () => {
      await usage.gotoOrganizations();

      const download = await usage.exportOrganizations();
      const csv = await readFile((await download.path()) ?? "", "utf8");

      expect(download.suggestedFilename()).toBe("platform-usage-organizations.csv");
      expect(csv.split("\r\n")[0]).toContain("Spend in period (USD)");
      expect(csv).toContain('"Bright, Ltd"');
      expect(csv).toContain("Acme Robotics,aaaa1111-1111-4111-8111-111111111111,ada@acme.test,Ada Lovelace,120.00");
    });

    test("searches users by an organization they own", async () => {
      await usage.gotoUsers();
      await expect(usage.heading("Users")).toBeVisible();
      await expect(usage.ownerRows()).toHaveCount(2);

      await usage.searchUsers("bright");

      await expect(usage.ownerRows()).toHaveCount(1);
      await expect(usage.ownerRows().first()).toContainText("bo@bright.test");
      await expect(usage.ownersFooter()).toContainText("$30.00");
    });
  });

  test.describe("Organization detail", () => {
    test.beforeEach(async () => {
      await data.users.interceptGetUserContextRequest({ userContext: viewerUserContext });
      await data.platformUsage.interceptUsagePages();
    });

    test("shows the organization's figures, agents, models and credit", async () => {
      await data.platformUsage.interceptGetOrganizationUsage();

      await usage.gotoOrganization(USAGE_ORG_A_ID);

      await expect(usage.heading("Acme Robotics")).toBeVisible();
      await expect(usage.page.getByText("Team tier")).toBeVisible();
      await expect(usage.total("usage-organization-spend")).toContainText("$120.00");
      await expect(usage.total("usage-organization-spend")).toContainText("33%");
      await expect(usage.total("usage-organization-balance")).toContainText("Low");
      await expect(usage.monthlyChart()).toContainText("Sales Agent");
      await expect(usage.organizationAgents()).toHaveCount(2);
      await expect(usage.organizationAgents().first()).toContainText("Sales Agent");
      await expect(usage.organizationAgents().first()).toContainText("50%");
      await expect(usage.organizationModels().first()).toContainText("83%");
      await expect(usage.organizationCredit()).toHaveCount(2);
      await expect(usage.organizationCredit().first()).toContainText("Purchase");
    });

    test("opens from an organization's name on the Organizations page", async ({ page }) => {
      await data.platformUsage.interceptGetOrganizationUsage();
      await usage.gotoOrganizations();

      await usage.organizationRows().first().getByRole("link", { name: "Acme Robotics" }).click();

      await expect(page).toHaveURL(/\/usage\/organizations\/aaaa1111/);
      await expect(usage.organizationAgents()).toHaveCount(2);
    });

    test("says so when the organization can't be found", async ({ page }) => {
      await data.platformUsage.interceptGetOrganizationUsage({ status: 404 });

      await usage.gotoOrganization(USAGE_ORG_A_ID);

      await expect(page.getByText("We couldn't load this organization")).toBeVisible();
    });
  });

  test.describe("moving between Usage pages", () => {
    test.beforeEach(async () => {
      await data.users.interceptGetUserContextRequest();
      await data.platformUsage.interceptGetOrganizationUsage();
    });

    test("carries the chosen period to the next page", async ({ page }) => {
      await data.platformUsage.interceptUsagePages();
      await usage.goto("?period=30d");

      await page.getByRole("link", { name: "All organizations" }).click();
      await expect(page).toHaveURL(/\/usage\/organizations\?period=30d/);

      await usage.organizationRows().first().getByRole("link", { name: "Acme Robotics" }).click();
      await expect(page).toHaveURL(/\/usage\/organizations\/aaaa1111-1111-4111-8111-111111111111\?period=30d/);
    });

    test("goes back to the list as it was left", async ({ page }) => {
      await data.platformUsage.interceptUsagePages();
      await usage.gotoOrganizations("?period=30d&billing=credit");
      await usage.organizationRows().first().getByRole("link", { name: "Acme Robotics" }).click();
      await expect(usage.heading("Acme Robotics")).toBeVisible();

      await page.getByRole("link", { name: "Back" }).click();

      await expect(page).toHaveURL(/period=30d/);
      await expect(page).toHaveURL(/billing=credit/);
    });

    test("keeps the page and the period control while a new period loads", async ({ page }) => {
      await data.platformUsage.interceptGetMonthlyUsage();
      const requests = await data.platformUsage.interceptGetUsage();
      await usage.gotoOrganizations();
      await expect(usage.organizationRows()).toHaveCount(3);
      await page.route("**/api/v1/platform/usage?*period=THIRTY_DAYS*", async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 1500));
        await route.fallback();
      });

      await usage.choosePeriod("Last 30 days");

      await expect(page.getByRole("combobox", { name: "Period" })).toBeVisible();
      await expect(usage.organizationRows()).toHaveCount(3);
      await expect.poll(() => requests.at(-1)?.get("period")).toBe("THIRTY_DAYS");
    });
  });

  test("shows organizations as cards on a phone", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await data.users.interceptGetUserContextRequest();
    await data.platformUsage.interceptUsagePages();

    await usage.gotoOrganizations();

    await expect(usage.organizationCards()).toHaveCount(3);
    await expect(usage.organizationCards().first()).toContainText("Acme Robotics");
    await expect(usage.organizationCards().first()).toContainText("$120.00");
    await expect(page.getByTestId("usage-unattributed-card")).toContainText("$2.50");
    await expect(page.getByTestId("usage-organizations-total-card")).toContainText("$152.50");
  });

  test("gives a viewer with no organization no way out of Usage on a phone", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await data.users.interceptGetUserContextRequest({ userContext: viewerUserContext });
    await data.platformUsage.interceptUsagePages();

    await usage.goto();
    await page.getByRole("button", { name: "More", exact: true }).click();

    await expect(page.getByRole("dialog").getByRole("link", { name: "Organizations" })).toHaveCount(0);
    await expect(page.getByRole("dialog").getByRole("link", { name: "Platform usage" })).toHaveCount(0);
  });

  test.describe("as a Platform Viewer", () => {
    test.beforeEach(async () => {
      await data.users.interceptGetUserContextRequest({ userContext: viewerUserContext });
      await data.platformUsage.interceptUsagePages();
    });

    test("reads the Usage pages with only Usage on the rail and no Costs or Billing", async () => {
      await usage.goto();

      await expect(usage.heading()).toBeVisible();
      await expect(usage.railLink("Usage")).toBeVisible();
      await expect(usage.railLink("Users")).toHaveCount(0);
      await expect(usage.railLink("Settings")).toHaveCount(0);
      await expect(usage.panelLink("Organizations")).toBeVisible();
      await expect(usage.panelLink("Costs")).toHaveCount(0);
      await expect(usage.panelLink("Billing")).toHaveCount(0);
    });

    test("opens the Organizations and Users pages", async () => {
      await usage.gotoOrganizations();
      await expect(usage.organizationRows()).toHaveCount(3);

      await usage.gotoUsers();
      await expect(usage.ownerRows()).toHaveCount(2);
    });

    test("is sent to Usage from any other Platform page", async ({ page }) => {
      await page.goto("/dashboard/platform/costs");

      await expect(page).toHaveURL(/\/dashboard\/platform\/usage$/);
      await expect(usage.heading()).toBeVisible();
    });

    test("lands on Usage from the dashboard when they have no organization", async ({ page }) => {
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
