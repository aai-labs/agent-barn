import { expect, test } from "@playwright/test";

import { CustomApiDataSupport } from "../pages/data-support/custom-api-data-support.po";
import { mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";

test.describe("Custom API connection link from chat", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("adds an isolated connection to a running Agent without a restart, prefilled from the link", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({ running: true, empty: true, connectionLink: "?name=FreeAPI&base_url=https%3A%2F%2Fapi.freeapi.so" });
    const heading = page.getByRole("heading", { name: /Connect an API/ });
    await expect(heading).toBeVisible();
    await expect(page.getByLabel("Connection name")).toHaveValue("FreeAPI");
    await expect(page.getByLabel("Allowed base URL")).toHaveValue("https://api.freeapi.so");
    await expect(page.getByRole("switch")).toHaveCount(0);
    await expect(page.getByText("never in a chat")).toBeVisible();
    await page.getByLabel("Authentication").click();
    await page.getByRole("option", { name: "Bearer token" }).click();
    await page.getByLabel("API token").fill("fixture-token");
    await page.screenshot({ path: test.info().outputPath("connection-link-filled.png"), fullPage: true });
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Saved." })).toBeVisible();
    await expect(page.getByText("tell the Agent it's saved")).toBeVisible();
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

  test("replaces the credential of a named connection without a restart", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({ running: true, isolatedConnection: true, connectionLink: "?connection=inventory-api" });
    await expect(page.getByRole("heading", { name: /Update an API connection/ })).toBeVisible();
    await expect(page.getByLabel("Connection name")).toHaveValue("Inventory API");
    await page.getByLabel("API token").fill("fixture-rotated");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Saved." })).toBeVisible();
    expect(data.requests[0].url).toMatch(/\/55555555-5555-4555-8555-555555555555\/apply$/);
    expect(data.requests[0].body).toMatchObject({ isolated: true, restart: false, auth: { token: "fixture-rotated" } });
    expect(data.lifecycleRequests).toEqual([]);
  });

  test("sends a direct connection on a running Agent to its integrations instead of failing", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({ running: true, connectionLink: "?connection=inventory-api" });
    await expect(page.getByRole("alert").filter({ hasText: "gives this Agent its credential directly" })).toBeVisible();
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
    await expect(page.getByRole("alert").filter({ hasText: "You can't add connections to this Agent" })).toBeVisible();
    await page.screenshot({ path: test.info().outputPath("connection-link-no-access.png"), fullPage: true });
    await expect(page.getByLabel("API token")).toHaveCount(0);
    expect(data.requests).toHaveLength(0);
  });

  test("says when the link names a connection this Agent does not have", async ({ page }) => {
    const data = new CustomApiDataSupport(page);
    await data.open({ running: true, connectionLink: "?connection=unknown" });
    await expect(page.getByRole("alert").filter({ hasText: "has no connection called unknown" })).toBeVisible();
  });
});
