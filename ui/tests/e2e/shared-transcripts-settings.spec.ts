import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { membershipContext } from "../fixtures/mcp-servers";
import { MOCK_AGENT_ID } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const LIVE_ID = "6b6b6b6b-6b6b-4b6b-8b6b-6b6b6b6b6b6b";
const REVOKED_ID = "7c7c7c7c-7c7c-4c7c-8c7c-7c7c7c7c7c7c";

function share(overrides: Record<string, unknown>) {
  return {
    id: LIVE_ID,
    agent_id: MOCK_AGENT_ID,
    agent_name: "Maya",
    title: "Rotating API keys",
    platform_key: "web",
    message_count: 4,
    view_count: 12,
    created_at: "2026-12-03T10:00:00Z",
    revoked_at: null,
    status: "LIVE",
    shared_by_display: "member@example.com",
    shared_by_me: false,
    can_restore: false,
    path: "/s/liveShareToken_0123456789abcdefghijklmnopqrstu",
    ...overrides,
  };
}

/** Opens Settings → Shared chats with a stubbed list; returns the requests that changed it. */
async function openSharedChats(page: Page, role: "OWNER" | "MEMBER", items: Record<string, unknown>[]) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: membershipContext(role) });
  await data.users.interceptGetOrganizationsRequest();
  await data.organizations.interceptAgentSettings();

  let list = items;
  const changes: { method: string; url: string; body?: unknown }[] = [];
  await page.route(`**/api/v1/organizations/${TEST_ORG_ID}/shared-transcripts**`, async (route) => {
    const request = route.request();
    if (request.method() === "GET") {
      return route.fulfill({ json: { page: 1, page_size: 25, total: list.length, items: list } });
    }
    const segments = new URL(request.url()).pathname.split("/");
    const restoring = segments.at(-1) === "restore";
    const id = restoring ? segments.at(-2) : segments.at(-1);
    changes.push({ method: request.method(), url: request.url(), body: request.postDataJSON() ?? undefined });
    if (restoring) {
      list = list.map((item) =>
        item.id === id ? { ...item, status: "LIVE", revoked_at: null, can_restore: false } : item,
      );
      return route.fulfill({ json: list.find((item) => item.id === id) });
    }
    if (request.method() === "DELETE") {
      list = list.map((item) =>
        item.id === id ? { ...item, status: "REVOKED", revoked_at: "2026-12-03T11:00:00Z", can_restore: true } : item,
      );
      return route.fulfill({ status: 204 });
    }
    const title = (request.postDataJSON() as { title: string }).title;
    list = list.map((item) => (item.id === id ? { ...item, title } : item));
    return route.fulfill({ json: list.find((item) => item.id === id) });
  });

  await page.goto(`/dashboard/${TEST_ORG_ID}/settings?tab=shared-chats`);
  return changes;
}

test.describe("Settings → Shared chats", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("an Owner sees every share with who shared it, and renames and revokes one", async ({ page }) => {
    const changes = await openSharedChats(page, "OWNER", [
      share({}),
      share({ id: REVOKED_ID, title: "Old onboarding chat", status: "REVOKED", shared_by_me: true }),
    ]);

    const list = page.getByRole("list", { name: "Shared chats" });
    await expect(list).toContainText("Rotating API keys");
    await expect(list).toContainText("Maya · Web Chat · 4 messages · 12 views · Shared 3 December 2026 · by member@example.com");
    await expect(list).toContainText("Old onboarding chat");
    await expect(page.getByRole("button", { name: "Revoke Old onboarding chat" })).toHaveCount(0);

    await page.getByRole("button", { name: "Rename Rotating API keys" }).click();
    await page.getByLabel("Title", { exact: true }).fill("Key rotation, step by step");
    await page.getByRole("button", { name: "Save title" }).click();
    await expect(list).toContainText("Key rotation, step by step");

    await page.getByRole("button", { name: "Revoke Key rotation, step by step" }).click();
    await page.getByRole("button", { name: "Revoke link" }).click();
    await expect(page.getByRole("button", { name: "Revoke Key rotation, step by step" })).toHaveCount(0);

    expect(changes.map(({ method, body }) => ({ method, body }))).toEqual([
      { method: "PATCH", body: { title: "Key rotation, step by step" } },
      { method: "DELETE", body: undefined },
    ]);
    expect(changes.every((change) => change.url.endsWith(`/shared-transcripts/${LIVE_ID}`))).toBe(true);
  });

  test("a Member sees the section for their own shares, without sharer names", async ({ page }) => {
    await openSharedChats(page, "MEMBER", [share({ shared_by_me: true, shared_by_display: "member@example.com" })]);

    await expect(page.getByRole("heading", { name: "Shared chats" })).toBeVisible();
    await expect(page.getByText("The chats you have shared.", { exact: false })).toBeVisible();
    const list = page.getByRole("list", { name: "Shared chats" });
    await expect(list).toContainText("Rotating API keys");
    await expect(list).not.toContainText("member@example.com");
  });

  test("a live share shows its link to open or copy", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await openSharedChats(page, "OWNER", [share({})]);

    const url = `${new URL(page.url()).origin}/s/liveShareToken_0123456789abcdefghijklmnopqrstu`;
    const open = page.getByRole("link", { name: "Open Rotating API keys" });
    await expect(open).toHaveAttribute("href", url);
    await expect(open).toHaveAttribute("target", "_blank");
    await page.getByRole("button", { name: "Copy link to Rotating API keys" }).click();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(url);
  });

  test("a revoked share can be restored; a taken-down one can't", async ({ page }) => {
    const changes = await openSharedChats(page, "OWNER", [
      share({ status: "REVOKED", revoked_at: "2026-12-03T11:00:00Z", can_restore: true }),
      share({ id: REVOKED_ID, title: "Reported chat", status: "TAKEN_DOWN", revoked_at: "2026-12-03T11:00:00Z" }),
    ]);

    const list = page.getByRole("list", { name: "Shared chats" });
    await expect(list).toContainText("Taken down");
    await expect(list).toContainText("A Platform Administrator took this link down. It can't be restored.");
    await expect(page.getByRole("button", { name: "Restore Reported chat" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Open Rotating API keys" })).toHaveCount(0);

    await page.getByRole("button", { name: "Restore Rotating API keys" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Restore link" }).click();

    await expect(page.getByRole("link", { name: "Open Rotating API keys" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Revoke Rotating API keys" })).toBeVisible();
    expect(changes.map(({ method, url }) => `${method} ${new URL(url).pathname.split("/").slice(-2).join("/")}`)).toEqual([
      `POST ${LIVE_ID}/restore`,
    ]);
  });

  test("a Member who lost access to the Agent can't restore their share", async ({ page }) => {
    await openSharedChats(page, "MEMBER", [
      share({ shared_by_me: true, status: "REVOKED", revoked_at: "2026-12-03T11:00:00Z", can_restore: false }),
    ]);

    const list = page.getByRole("list", { name: "Shared chats" });
    await expect(list).toContainText("You no longer have access to share from this Agent, so you can't restore it.");
    await expect(page.getByRole("button", { name: "Restore Rotating API keys" })).toHaveCount(0);
  });

  test("says when nothing has been shared", async ({ page }) => {
    await openSharedChats(page, "OWNER", []);

    await expect(page.getByText("No shared chats yet")).toBeVisible();
  });
});
