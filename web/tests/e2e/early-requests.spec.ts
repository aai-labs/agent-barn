import { expect, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";
import { DashboardPage } from "../pages/dashboard-page.po";

// index.html starts the session refresh and the first reads before the app's code loads;
// the app takes their answers instead of asking again. One that hangs gives up after 10s
// and the app asks for itself, so it delays the first page but never blocks it.
test.describe("Requests started before the app loads", () => {
  let dashboardPage: DashboardPage;
  let data: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    dashboardPage = new DashboardPage(page);
    data = new DataSupport(page);

    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.organizations.interceptGetOrganizationLlmBudget();
    await data.agents.interceptGetAgentsRequest();
    await data.agents.interceptGetAgentHealthRequest();
  });

  test("answers the app's first refresh and account read with the ones already sent", async ({ page }) => {
    await data.auth.answerOnlyEarlyRequests();

    await dashboardPage.goto();

    await expect(page.getByRole("heading", { name: /your team/i })).toBeVisible();
    await expect(page).toHaveURL(/\/dashboard\//);
  });

  test("reads the account once on a page load", async ({ page }) => {
    const accountReads: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "GET" && new URL(request.url()).pathname === "/api/v1/auth/me") {
        accountReads.push(request.url());
      }
    });

    await dashboardPage.goto();

    await expect(page.getByRole("heading", { name: /your team/i })).toBeVisible();
    // The layout's hook mounts just after the page renders; a second read came then.
    await page.waitForTimeout(1_500);
    expect(accountReads).toHaveLength(1);
  });

  test("gives up on a refresh that hangs, and the app refreshes itself", async ({ page }) => {
    const refreshes: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().endsWith("/api/v1/auth/refresh")) refreshes.push(request.url());
    });
    await data.auth.hangFirstRequest("/api/v1/auth/refresh");

    await dashboardPage.goto();

    await expect(page.getByRole("heading", { name: /your team/i })).toBeVisible({ timeout: 25_000 });
    await expect(page).toHaveURL(/\/dashboard\//);
    expect(refreshes).toHaveLength(2);
  });

  test("gives up on an account read that hangs, and the app reads it itself", async ({ page }) => {
    await data.auth.hangFirstRequest("/api/v1/auth/me");

    await dashboardPage.goto();

    await expect(page.getByRole("heading", { name: /your team/i })).toBeVisible({ timeout: 25_000 });
  });
});
