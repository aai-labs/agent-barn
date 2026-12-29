import { expect, test, type Page } from "@playwright/test";

import { AppNavigation } from "../pages/app-navigation.po";
import { DataSupport } from "../pages/data-support/data-support.po";

/**
 * Two tabs share one refresh cookie, and every refresh rotates it: the server revokes the
 * token it was given and sets a new one. A tab that refreshes with a token it kept in
 * memory, rather than the cookie, sends a token the other tab has already used up, is
 * refused, and logs the user out. This mock models that server and the shared cookie.
 */
class RotatingSessionServer {
  private sequence = 0;
  private validRefreshTokens = new Set<string>(["refresh-0"]);
  private expiredAccessTokens = new Set<string>();
  private issuedAccessTokens: string[] = [];
  cookie = "refresh-0";
  refusedRefreshes = 0;

  async attach(page: Page) {
    // Registered after the data mocks, so it sees every API call first.
    await page.route("**/api/**", async (route) => {
      const request = route.request();
      if (request.url().endsWith("/api/v1/auth/refresh")) {
        const body = request.postDataJSON() as { refresh_token?: string } | null;
        const presented = body?.refresh_token ?? this.cookie;
        if (!this.validRefreshTokens.delete(presented)) {
          this.refusedRefreshes += 1;
          await route.fulfill({
            status: 401,
            contentType: "application/json",
            body: JSON.stringify({ detail: "Invalid or revoked refresh token" }),
          });
          return;
        }
        this.sequence += 1;
        const refreshToken = `refresh-${this.sequence}`;
        const accessToken = `access-${this.sequence}`;
        this.validRefreshTokens.add(refreshToken);
        this.issuedAccessTokens.push(accessToken);
        this.cookie = refreshToken;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            access_token: accessToken,
            refresh_token: refreshToken,
            token_type: "bearer",
          }),
        });
        return;
      }

      const bearer = request.headers()["authorization"]?.replace(/^Bearer /, "");
      if (bearer && this.expiredAccessTokens.has(bearer)) {
        await route.fulfill({
          status: 401,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Token expired" }),
        });
        return;
      }
      await route.fallback();
    });
  }

  /** Every access token issued so far reaches its 30-minute expiry. */
  expireAccessTokens() {
    this.issuedAccessTokens.forEach((token) => this.expiredAccessTokens.add(token));
  }
}

async function mockDashboard(page: Page) {
  const data = new DataSupport(page);
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  await data.users.interceptGetUsersRequest();
  await data.organizations.interceptGetOrganizationLlmBudget();
  await data.agents.interceptGetAgentsRequest();
  await data.agents.interceptGetAgentHealthRequest();
}

test.describe("Session refresh across tabs", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("a tab stays signed in after another tab refreshed the session", async ({ context }) => {
    const server = new RotatingSessionServer();
    const tabA = await context.newPage();
    const tabB = await context.newPage();
    for (const tab of [tabA, tabB]) {
      await mockDashboard(tab);
      await server.attach(tab);
    }

    await new AppNavigation(tabA).gotoHome();
    await expect(tabA.getByRole("heading", { name: /your team/i })).toBeVisible();

    // Opening a second tab refreshes with the cookie and rotates it.
    await new AppNavigation(tabB).gotoHome();
    await expect(tabB.getByRole("heading", { name: /your team/i })).toBeVisible();

    server.expireAccessTokens();
    const refreshed = tabA.waitForResponse("**/api/v1/auth/refresh");
    await new AppNavigation(tabA).mainLink("Settings").click();
    await refreshed;

    expect(server.refusedRefreshes).toBe(0);
    await expect(tabA).not.toHaveURL(/\/login/);
  });
});
