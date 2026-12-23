import { expect, test } from "@playwright/test";

import { LoginPage } from "../pages/login-page.po";

/**
 * Whether an address is a page's own code, which the router loads on demand: a built chunk
 * (`costs-AbC123.js`) or, in development, the split part of the route file
 * (`costs.tsx?tsr-split=component`). The rest of a route file is in the app's first code.
 */
const isPageCode = (address: string, page: string) => {
  const url = new URL(address);
  const file = url.pathname.split("/").pop() ?? "";
  return file === `${page}.tsx`
    ? url.searchParams.has("tsr-split")
    : file.startsWith(`${page}-`) && file.endsWith(".js");
};

// The app fetches the code of the most-visited pages ahead of a visit, once the first page
// has settled. On a slow link those downloads share the connection with the page being
// opened, so a page that sends the visitor straight on must not start them: the code of
// the page the visitor lands on comes first.
test.describe("Warming the most-visited pages", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("waits for the log-in page when a signed-out visit is sent there", async ({ page }) => {
    await page.route("**/api/v1/auth/refresh", (route) =>
      route.fulfill({
        status: 401,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Refresh token is required" }),
      }),
    );
    // The log-in page's code arrives late, as it would behind a slow link.
    let loginCodeDeliveredAt = Number.POSITIVE_INFINITY;
    await page.route(
      (url) => isPageCode(url.href, "login"),
      async (route) => {
        const response = await route.fetch();
        await new Promise((resolve) => setTimeout(resolve, 1_500));
        loginCodeDeliveredAt = Date.now();
        await route.fulfill({ response });
      },
    );
    let warmUpStartedAt: number | null = null;
    page.on("request", (request) => {
      if (warmUpStartedAt === null && isPageCode(request.url(), "costs")) warmUpStartedAt = Date.now();
    });

    await page.goto("/dashboard");

    await expect(page).toHaveURL(/\/login\?next=%2Fdashboard$/);
    await expect(new LoginPage(page).title()).toBeVisible();
    // It still warms, once the log-in page is in place.
    await expect.poll(() => warmUpStartedAt).not.toBeNull();
    expect(warmUpStartedAt).toBeGreaterThan(loginCodeDeliveredAt);
  });
});
