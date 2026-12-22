import { expect, test } from "@playwright/test";

import authFixture from "../fixtures/auth.json";
import { TEST_ORG_ID } from "../constants";
import { CustomApiDataSupport } from "../pages/data-support/custom-api-data-support.po";
import { MOCK_AGENT_ID, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { LoginPage } from "../pages/login-page.po";

const LINK = `/connect/${TEST_ORG_ID}/${MOCK_AGENT_ID}`;
const INTEGRATIONS = `/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/configuration?section=keys`;

test.describe("Custom API connection link from chat", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("adds an isolated connection to a running Agent without a restart, prefilled from the link", async ({
    page,
  }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({
      running: true,
      empty: true,
      connectionLink: "?name=FreeAPI&base_url=https%3A%2F%2Fapi.freeapi.so",
    });
    await expect(page.getByRole("heading", { name: "Add your FreeAPI key for Maya" })).toBeVisible();
    // Only the form: none of the dashboard's navigation.
    await expect(page.getByRole("navigation")).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Open Maya's integrations in Agent Barn" })).toHaveAttribute(
      "href",
      INTEGRATIONS,
    );
    await expect(page.getByLabel("Connection name")).toHaveValue("FreeAPI");
    await expect(page.getByLabel("Allowed base URL")).toHaveValue("https://api.freeapi.so");
    await expect(page.getByRole("switch")).toHaveCount(0);
    await expect(page.getByText("Never paste the key in chat")).toBeVisible();
    // A new connection starts on a bearer token, so the key field is there to fill in.
    await expect(page.getByLabel("Authentication")).toHaveText("Bearer token");
    await page.getByLabel("API token").fill("fixture-token");
    await page.screenshot({ path: test.info().outputPath("connection-link-filled.png"), fullPage: true });
    await page.getByRole("button", { name: "Save key" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Saved" })).toBeVisible();
    await expect(page.getByText("tell Maya it's saved")).toBeVisible();
    await page.screenshot({ path: test.info().outputPath("connection-link-saved.png"), fullPage: true });
    expect(data.requests).toHaveLength(1);
    expect(data.requests[0].url).toMatch(/custom-api-connections$/);
    expect(data.requests[0].body).toMatchObject({
      name: "FreeAPI",
      base_url: "https://api.freeapi.so",
      isolated: true,
      auth: { type: "bearer", token: "fixture-token" },
    });
    expect(data.requests[0].body).not.toHaveProperty("restart");
    expect(data.lifecycleRequests).toEqual([]);
  });

  test("fits a phone without sideways scrolling", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const data = new CustomApiDataSupport(page);
    await data.open({
      running: true,
      empty: true,
      connectionLink: "?name=FreeAPI&base_url=https%3A%2F%2Fapi.freeapi.so",
    });
    await expect(page.getByRole("heading", { name: "Add your FreeAPI key for Maya" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: test.info().outputPath("connection-link-narrow.png"), fullPage: true });
  });

  test("replaces the credential of a named connection without a restart", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({ running: true, isolatedConnection: true, connectionLink: "?connection=inventory-api" });
    await expect(page.getByRole("heading", { name: "Replace the Inventory API key for Maya" })).toBeVisible();
    await expect(page.getByLabel("Connection name")).toHaveValue("Inventory API");
    await page.getByLabel("API token").fill("fixture-rotated");
    await page.getByRole("button", { name: "Save key" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Saved" })).toBeVisible();
    expect(data.requests[0].url).toMatch(/\/55555555-5555-4555-8555-555555555555\/apply$/);
    expect(data.requests[0].body).toMatchObject({ isolated: true, restart: false, auth: { token: "fixture-rotated" } });
    expect(data.lifecycleRequests).toEqual([]);
  });

  test("sends a direct connection on a running Agent to its integrations instead of failing", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({ running: true, connectionLink: "?connection=inventory-api" });
    await expect(page.getByRole("alert").filter({ hasText: "gives Maya its credential directly" })).toBeVisible();
    await page.screenshot({ path: test.info().outputPath("connection-link-direct-connection.png"), fullPage: true });
    await expect(page.getByLabel("API token")).toHaveCount(0);
    expect(data.requests).toHaveLength(0);
  });

  test("says clearly when the person cannot manage this Agent's secrets", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({
      empty: true,
      actions: mockAgentAllowedActions.filter((action) => action !== "agent.secret.manage"),
      connectionLink: "?name=FreeAPI",
    });
    await expect(
      page.getByRole("alert").filter({ hasText: "You don't have permission to add connections to Maya" }),
    ).toBeVisible();
    await expect(page.getByRole("link", { name: "Go to your dashboard" })).toHaveAttribute("href", "/dashboard");
    await page.screenshot({ path: test.info().outputPath("connection-link-no-access.png"), fullPage: true });
    await expect(page.getByLabel("API token")).toHaveCount(0);
    expect(data.requests).toHaveLength(0);
  });

  test("stays on the page with a clear message for an Organization the person isn't in", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({ empty: true, connectionLink: "?name=FreeAPI" });
    const elsewhere = `/connect/99999999-9999-4999-8999-999999999999/${MOCK_AGENT_ID}?name=FreeAPI`;
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, (route) =>
      route.fulfill({ status: 404, json: { detail: "Agent not found" } }),
    );
    await page.goto(elsewhere);
    await expect(
      page.getByRole("alert").filter({ hasText: "You don't have permission to add connections to this Agent" }),
    ).toBeVisible();
    // The Organization fallback would redirect once the stores settle; give it the chance.
    await page.waitForLoadState("networkidle");
    expect(new URL(page.url()).pathname).toBe(new URL(elsewhere, page.url()).pathname);
    await expect(
      page.getByRole("alert").filter({ hasText: "You don't have permission to add connections to this Agent" }),
    ).toBeVisible();
    await expect(page.getByRole("link", { name: "Go to your dashboard" })).toHaveAttribute("href", "/dashboard");
    await page.screenshot({ path: test.info().outputPath("connection-link-not-a-member.png"), fullPage: true });
  });

  test("says when the link names a connection this Agent does not have", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({ running: true, connectionLink: "?connection=unknown" });
    await expect(page.getByRole("alert").filter({ hasText: "has no connection called unknown" })).toBeVisible();
  });

  test("a signed-out person logs in and comes back to the link", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    const query = "?name=FreeAPI&base_url=https%3A%2F%2Fapi.freeapi.so";
    await data.open({ running: true, empty: true, signedOut: true, connectionLink: query });
    await page.waitForURL(/\/login\?next=/);
    expect(new URL(page.url()).searchParams.get("next")).toBe(`${LINK}${query}`);
    await new LoginPage(page).login(authFixture.validUser.email, authFixture.validUser.password);
    await page.waitForURL(`**${LINK}${query}`);
    await expect(page.getByRole("heading", { name: "Add your FreeAPI key for Maya" })).toBeVisible();
  });
});
