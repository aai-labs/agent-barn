import { expect, test, type Page } from "@playwright/test";

import authFixture from "../fixtures/auth.json";
import { DataSupport } from "../pages/data-support/data-support.po";
import { LoginPage } from "../pages/login-page.po";

const REQUEST_ID = "0f6b1b0e-3c1d-4f43-9a55-5d6f0c1f2a11";
const CONSENT = `/oauth/consent?request=${REQUEST_ID}`;
const APP_CALLBACK = "https://app.example/cb";

function authorizationRequest(overrides: Record<string, unknown> = {}) {
  return {
    id: REQUEST_ID,
    client_id: "3f1c2b8e-0d7a-4f55-9a61-0a6c9b1e2d33",
    client_name: "Notes App",
    client_id_is_url: false,
    redirect_origin: "https://app.example",
    loopback_only: false,
    requested_access_mode: "FULL",
    organization_id: "6a1f0d52-9b0e-4c55-8d61-1f2e3a4b5c6d",
    organization_name: "Acme",
    expires_at: "2026-12-09T10:10:00Z",
    ...overrides,
  };
}

async function anAppIsAsking(page: Page, request = authorizationRequest()) {
  const decisions: { decision: string; body: unknown }[] = [];
  await page.route(`**/api/v1/oauth/authorization-requests/${REQUEST_ID}`, (route) =>
    route.fulfill({ json: request }),
  );
  await page.route(`**/api/v1/oauth/authorization-requests/${REQUEST_ID}/*`, async (route) => {
    const decision = new URL(route.request().url()).pathname.split("/").pop() ?? "";
    decisions.push({ decision, body: route.request().postDataJSON() });
    const result = decision === "approve" ? "code=the-code" : "error=access_denied";
    await route.fulfill({ json: { redirect_url: `${APP_CALLBACK}?${result}&state=xyz` } });
  });
  await page.route(`${APP_CALLBACK}**`, (route) =>
    route.fulfill({ contentType: "text/html", body: "<h1>Back in the app</h1>" }),
  );
  return decisions;
}

test.describe("Connecting an AI app", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test.describe("when signed in", () => {
    test.beforeEach(async ({ page }) => {
      const data = new DataSupport(page);
      await data.auth.interceptRefreshRequest();
      await data.users.interceptGetUserContextRequest();
      await data.users.interceptGetOrganizationsRequest();
    });

    test("allows read-only access and returns to the app with a code", async ({ page }) => {
      const decisions = await anAppIsAsking(page);

      await page.goto(CONSENT);
      await expect(page.getByRole("heading", { name: "Connect Notes App to Agent Barn" })).toBeVisible();
      await expect(page.getByText("Agent Barn has not verified this app's name.")).toBeVisible();
      await expect(page.getByText("https://app.example")).toBeVisible();
      await page.getByLabel(/Read-only/).check();
      await page.getByRole("button", { name: "Allow" }).click();

      await page.waitForURL(`${APP_CALLBACK}?code=the-code&state=xyz`);
      expect(decisions).toEqual([{ decision: "approve", body: { access_mode: "READ_ONLY" } }]);
    });

    test("offers only read-only when the app asked for it, and can deny", async ({ page }) => {
      const decisions = await anAppIsAsking(
        page,
        authorizationRequest({ requested_access_mode: "READ_ONLY", loopback_only: true }),
      );

      await page.goto(CONSENT);
      await expect(page.getByLabel(/Full access/)).toBeDisabled();
      await expect(page.getByText(/receives your answer on your own computer/)).toBeVisible();
      await page.getByRole("button", { name: "Deny" }).click();

      await page.waitForURL(`${APP_CALLBACK}?error=access_denied&state=xyz`);
      expect(decisions.map((entry) => entry.decision)).toEqual(["deny"]);
    });

    test("explains a request that expired or was already answered", async ({ page }) => {
      await page.route(`**/api/v1/oauth/authorization-requests/${REQUEST_ID}`, (route) =>
        route.fulfill({ status: 404, json: { detail: "This sign-in request has expired or was already answered" } }),
      );

      await page.goto(CONSENT);

      await expect(page.getByRole("heading", { name: "This connection request is no longer open" })).toBeVisible();
    });

    test("tells someone whose email isn't verified why they can't connect", async ({ page }) => {
      const unverified =
        "Connecting an app needs a verified email address, as Personal API keys do, and yours isn't verified yet";
      await page.route(`**/api/v1/oauth/authorization-requests/${REQUEST_ID}`, (route) =>
        route.fulfill({ status: 403, json: { detail: unverified } }),
      );

      await page.goto(CONSENT);

      await expect(page.getByRole("heading", { name: "You can't connect this app here" })).toBeVisible();
      await expect(page.getByText(unverified)).toBeVisible();
      await expect(page.getByRole("button", { name: "Allow" })).toHaveCount(0);
    });
  });

  test("a signed-out person logs in and comes back to the request", async ({ page }) => {
    const data = new DataSupport(page);
    await page.route("**/api/v1/auth/refresh", (route) => route.fulfill({ status: 401, json: { detail: "Expired" } }));
    await data.auth.interceptLogoutRequest();
    await data.auth.interceptLoginRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await anAppIsAsking(page);

    await page.goto(CONSENT);
    await page.waitForURL(/\/login\?next=/);
    expect(new URL(page.url()).searchParams.get("next")).toBe(CONSENT);
    await expect(page.getByRole("link", { name: "Continue with Google" })).toHaveAttribute(
      "href",
      `/api/v1/auth/google/start?origin=login&next=${encodeURIComponent(CONSENT)}`,
    );
    await new LoginPage(page).login(authFixture.validUser.email, authFixture.validUser.password);

    await page.waitForURL(CONSENT);
    await expect(page.getByRole("heading", { name: "Connect Notes App to Agent Barn" })).toBeVisible();
  });
});
