import { expect, test, type Route } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";
import { DashboardPage } from "../pages/dashboard-page.po";

// The access token lives only in memory, so every page load refreshes it. When the API
// is down that refresh fails, and that must not end a session whose refresh cookie is
// still good: only the server refusing the refresh does.
test.describe("Session refresh during an API outage", () => {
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

  const outages: Record<string, (route: Route) => Promise<void>> = {
    "answers 503": (route) => route.fulfill({ status: 503, contentType: "text/plain", body: "Service Unavailable" }),
    "is unreachable": (route) => route.abort("connectionrefused"),
  };

  for (const [name, fail] of Object.entries(outages)) {
    test(`keeps the session when the API ${name}, and recovers on retry`, async ({ page }) => {
      // Registered last, so it wins over the mocks above until removed.
      const outage = (route: Route) => fail(route);
      await page.route("**/api/**", outage);

      await dashboardPage.goto();

      await expect(page.getByText("Can't reach Agent Barn")).toBeVisible();
      await expect(
        page.getByText("The server isn't responding right now. You're still signed in. Try again in a moment."),
      ).toBeVisible();
      await expect(page).toHaveURL(/\/dashboard\//);

      await page.unroute("**/api/**", outage);
      await page.getByRole("button", { name: "Try again" }).click();

      await expect(page.getByRole("heading", { name: /your team/i })).toBeVisible();
      await expect(page).toHaveURL(/\/dashboard\//);
    });
  }

  // A refresh that got no answer is the outage: asking again, or for the account, only adds
  // another wait of the client's timeout before the page can say so.
  test("reports the outage from the refresh, without asking again or reading the account", async ({ page }) => {
    const sent: string[] = [];
    const outage = (route: Route) => {
      sent.push(new URL(route.request().url()).pathname);
      return route.abort("connectionrefused");
    };
    await page.route("**/api/**", outage);

    await dashboardPage.goto();

    await expect(page.getByText("Can't reach Agent Barn")).toBeVisible();
    // index.html's early refresh, then the app's own.
    expect(sent).toEqual(["/api/v1/auth/refresh", "/api/v1/auth/refresh"]);
  });

  test("shows the account error, not the outage one, when the API refuses the account", async ({ page }) => {
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({
        status: 400,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Bad request" }),
      }),
    );

    await dashboardPage.goto();

    await expect(page.getByText("We couldn't load your account")).toBeVisible();
    await expect(page.getByText("Your account details are unavailable right now.")).toBeVisible();
    await expect(page.getByText("Can't reach Agent Barn")).toHaveCount(0);
    await expect(page.getByText(/session is valid/i)).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Retry account" })).toBeVisible();
    await expect(page).toHaveURL(/\/dashboard\//);
  });

  test("ends the session when the server refuses the refresh", async ({ page }) => {
    await data.auth.refuseRefresh();

    await dashboardPage.goto();

    await expect(page).toHaveURL(/\/login/);
  });

  // Every refresh rotates the shared cookie, so a refresh sent while another tab's is in
  // flight presents a token that tab is using up and is refused, though the session is
  // fine. The early refresh and the app's own both lose here; the next one, with the
  // cookie the other tab left, succeeds.
  test("stays signed in when the refreshes at start lose a race to another tab", async ({ page }) => {
    const refreshes = await data.auth.refuseRefresh({ times: 2 });

    await dashboardPage.goto();

    await expect(page.getByRole("heading", { name: /your team/i })).toBeVisible();
    await expect(page).toHaveURL(/\/dashboard\//);
    expect(refreshes()).toBe(3);
  });

  // The same race, then the API stops answering: that says nothing about the session, so
  // it stays. Going to log in would end it for every tab, since the log-in page signs out.
  test("keeps the session when a lost race is followed by an outage", async ({ page }) => {
    await page.route("**/api/v1/auth/refresh", (route) => route.abort("connectionrefused"));
    const refreshes = await data.auth.refuseRefresh({ times: 2 });
    const signOuts: string[] = [];
    page.on("request", (request) => {
      if (request.url().endsWith("/api/v1/auth/logout")) signOuts.push(request.url());
    });

    await dashboardPage.goto();

    await expect(page.getByText("Can't reach Agent Barn")).toBeVisible();
    await expect(page).toHaveURL(/\/dashboard\//);
    expect(refreshes()).toBe(3);
    expect(signOuts).toEqual([]);
  });

  // On a slow link the account read can wait past the client's timeout. Once the server
  // has refused the refresh, the page must not wait on it, nor call the visitor signed in.
  test("goes to log in without reading the account when the refresh is refused", async ({ page }) => {
    await data.auth.refuseRefresh();
    const accountReads: string[] = [];
    // Never answered: the read would time out after 30 seconds.
    await page.route("**/api/v1/auth/me", (route) => {
      accountReads.push(route.request().url());
    });

    await page.goto("/dashboard");

    await expect(page).toHaveURL(/\/login\?next=%2Fdashboard$/);
    await expect(page.getByText("Can't reach Agent Barn")).toHaveCount(0);
    expect(accountReads).toEqual([]);
  });
});
