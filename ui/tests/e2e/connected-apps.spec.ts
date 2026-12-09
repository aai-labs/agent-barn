import { expect, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";

const MCP_URL = "http://127.0.0.1:3000/api/v1/organizations/6a1f0d52-9b0e-4c55-8d61-1f2e3a4b5c6d/mcp";

test.describe("Connected apps on the account page", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.users.interceptChangePasswordRequest();
    await page.route("**/api/v1/auth/me/api-keys", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/v1/organizations/*/mcp-endpoint", (route) => route.fulfill({ json: { url: MCP_URL } }));

    let apps: Record<string, unknown>[] = [
      {
        id: "1d7f1f7e-1b2c-4e5f-9a6b-7c8d9e0f1a2b",
        client_id: "https://claude.ai/oauth/mcp-client-metadata",
        client_name: "Claude",
        organization_id: "6a1f0d52-9b0e-4c55-8d61-1f2e3a4b5c6d",
        organization_name: "Acme",
        access_mode: "READ_ONLY",
        created_at: "2026-12-09T10:00:00Z",
        last_used_at: null,
      },
    ];
    await page.route("**/api/v1/auth/me/connected-apps", (route) => route.fulfill({ json: apps }));
    await page.route("**/api/v1/auth/me/connected-apps/*", async (route) => {
      apps = [];
      await route.fulfill({ status: 204 });
    });
  });

  test("shows the Organization's MCP URL and how each app connects", async ({ page }) => {
    await page.goto("/dashboard/account");

    await expect(page.getByRole("heading", { name: "Connect an AI app" })).toBeVisible();
    await expect(page.getByText(MCP_URL, { exact: true })).toBeVisible();
    await expect(page.getByText(`claude mcp add --transport http agentbarn ${MCP_URL}`)).toBeVisible();
    await expect(page.getByText(/add the connector without an API key/)).toBeVisible();
  });

  test("lists a connected app and disconnects it", async ({ page }) => {
    await page.goto("/dashboard/account");

    await expect(page.getByText("Claude", { exact: true })).toBeVisible();
    await expect(page.getByText(/Acme · Read only/)).toBeVisible();
    await page.getByRole("button", { name: "Disconnect" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Disconnect" }).click();

    await expect(page.getByText("No connected apps.")).toBeVisible();
  });
});
