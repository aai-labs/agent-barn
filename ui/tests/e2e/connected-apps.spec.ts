import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { membershipContext } from "../fixtures/mcp-servers";
import { DataSupport } from "../pages/data-support/data-support.po";

const OTHER_ORG_ID = "33333333-3333-4333-8333-333333333333";

const mcpUrl = (organizationId: string) => `http://127.0.0.1:3000/api/v1/organizations/${organizationId}/mcp`;

/** Signed in with a membership in two Organizations; the MCP endpoint answers for the Organization asked about. */
async function signedIn(page: Page, role: "OWNER" | "MEMBER") {
  const context = membershipContext(role);
  const [membership] = context.organization_users;
  const other = {
    ...membership,
    id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    organization_id: OTHER_ORG_ID,
    organization: { ...membership.organization, id: OTHER_ORG_ID, name: "Beta Co" },
  };
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({
    userContext: { ...context, organization_users: [membership, other] },
  });
  await data.users.interceptGetOrganizationsRequest();
  await data.users.interceptChangePasswordRequest();
  await data.organizations.interceptAgentSettings();
  await page.route("**/api/v1/auth/me/api-keys", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/v1/auth/me/connected-apps", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/v1/organizations/*/mcp-endpoint", (route) => {
    const organizationId = new URL(route.request().url()).pathname.split("/").at(-2) ?? "";
    return route.fulfill({ json: { url: mcpUrl(organizationId) } });
  });
}

test.describe("AI apps in Organization Settings", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  for (const role of ["MEMBER", "OWNER"] as const) {
    test(`a ${role.toLowerCase()} sees the Organization's MCP URL and how each app connects`, async ({ page }) => {
      await signedIn(page, role);

      await page.goto(`/dashboard/${TEST_ORG_ID}/settings?tab=ai-apps`);

      await expect(page.getByRole("heading", { name: "AI apps", level: 1 })).toBeVisible();
      await expect(page.getByText(mcpUrl(TEST_ORG_ID), { exact: true })).toBeVisible();
      await expect(page.getByText(`claude mcp add --transport http agentbarn ${mcpUrl(TEST_ORG_ID)}`)).toBeVisible();
      await expect(page.getByText(/add the connector without an API key/)).toBeVisible();
    });
  }

  test("each Organization shows its own URL, and the account page shows none", async ({ page }) => {
    await signedIn(page, "MEMBER");

    await page.goto(`/dashboard/${OTHER_ORG_ID}/settings?tab=ai-apps`);
    await expect(page.getByText(mcpUrl(OTHER_ORG_ID), { exact: true })).toBeVisible();
    await page.goto(`/dashboard/${TEST_ORG_ID}/settings?tab=ai-apps`);
    await expect(page.getByText(mcpUrl(TEST_ORG_ID), { exact: true })).toBeVisible();
    await expect(page.getByText(mcpUrl(OTHER_ORG_ID), { exact: true })).toHaveCount(0);

    await page.goto("/dashboard/account");
    await expect(page.getByText(/open that Organization's Settings → AI apps/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Connect an AI app" })).toHaveCount(0);
    await expect(page.getByText(/\/mcp$/)).toHaveCount(0);
  });
});

test.describe("Connected apps on the account page", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.users.interceptChangePasswordRequest();
    await page.route("**/api/v1/auth/me/api-keys", (route) => route.fulfill({ json: [] }));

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

  test("lists a connected app and disconnects it", async ({ page }) => {
    await page.goto("/dashboard/account");

    await expect(page.getByText("Claude", { exact: true })).toBeVisible();
    await expect(page.getByText(/Acme · Read only/)).toBeVisible();
    await page.getByRole("button", { name: "Disconnect" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Disconnect" }).click();

    await expect(page.getByText("No connected apps.")).toBeVisible();
  });
});
