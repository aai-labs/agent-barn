import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { membershipContext } from "../fixtures/mcp-servers";
import { MOCK_AGENT_ID } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { listResponse } from "../support/shared-transcript-list";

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
    revoked_by_me: false,
    can_restore: false,
    path: "/s/liveShareToken_0123456789abcdefghijklmnopqrstu",
    ...overrides,
  };
}

/** Opens Settings → Shared chats with a stubbed list; returns the list requests and the changes sent. */
async function openSharedChats(page: Page, role: "OWNER" | "MEMBER", items: Record<string, unknown>[]) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: membershipContext(role) });
  await data.users.interceptGetOrganizationsRequest();
  await data.organizations.interceptAgentSettings();
  // Shared times read the same on any day the tests run.
  await page.clock.setFixedTime(new Date("2026-12-10T12:00:00Z"));

  let list = items;
  const changes: { method: string; url: string; body?: unknown }[] = [];
  const lists: URL[] = [];
  await page.route(`**/api/v1/organizations/${TEST_ORG_ID}/shared-transcripts**`, async (route) => {
    const request = route.request();
    if (request.method() === "GET") {
      lists.push(new URL(request.url()));
      return route.fulfill({ json: listResponse(list, new URL(request.url())) });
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
  return Object.assign(changes, { lists });
}

/** A row's ⋯ menu, opened. */
async function rowMenu(page: Page, title: string) {
  await page.getByRole("button", { name: `More actions for ${title}` }).click();
  return page.getByRole("menu");
}

test.describe("Settings → Shared chats", () => {
  test.use({ storageState: { cookies: [], origins: [] }, timezoneId: "UTC" });

  test("an Owner sees every live share with who shared it, and renames and revokes one", async ({ page }) => {
    const changes = await openSharedChats(page, "OWNER", [
      share({}),
      share({ id: REVOKED_ID, title: "Old onboarding chat", status: "REVOKED", shared_by_me: true }),
    ]);

    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(page.getByRole("tab", { name: "Live 1" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("tab", { name: "Revoked 1" })).toBeVisible();
    const row = table.getByRole("row", { name: /Rotating API keys/ });
    await expect(row).toContainText("Maya · Web Chat · 4 messages");
    await expect(row).toContainText("3 Dec, 10:00");
    await expect(row).toContainText("by member@example.com");
    await expect(row.getByRole("cell", { name: "12", exact: true })).toBeVisible();
    await expect(table).not.toContainText("Old onboarding chat");

    await (await rowMenu(page, "Rotating API keys")).getByRole("menuitem", { name: "Rename" }).click();
    await page.getByLabel("Title", { exact: true }).fill("Key rotation, step by step");
    await page.getByRole("button", { name: "Save title" }).click();
    await expect(table).toContainText("Key rotation, step by step");

    await (await rowMenu(page, "Key rotation, step by step")).getByRole("menuitem", { name: "Revoke…" }).click();
    await page.getByRole("button", { name: "Revoke link" }).click();
    await expect(table).toHaveCount(0);
    await expect(page.getByText("No live links.")).toBeVisible();
    await expect(page.getByRole("tab", { name: "Revoked 2" })).toBeVisible();

    expect(changes.map(({ method, body }) => ({ method, body }))).toEqual([
      { method: "PATCH", body: { title: "Key rotation, step by step" } },
      { method: "DELETE", body: undefined },
    ]);
    expect(changes.every((change) => change.url.endsWith(`/shared-transcripts/${LIVE_ID}`))).toBe(true);
    expect(changes.lists[0].searchParams.get("status")).toBe("LIVE");
  });

  test("fits a phone screen, cutting a long title short", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const title = "We build the platform thousands of support teams rely on every day, and this is a long title";
    await openSharedChats(page, "OWNER", [share({ title })]);

    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(table.getByRole("row", { name: /We build the platform/ })).toContainText("3 Dec, 10:00 · 12 views");
    const box = await table.boundingBox();
    expect(box!.x + box!.width).toBeLessThanOrEqual(390);
    const titleText = table.getByText(title, { exact: true });
    expect(await titleText.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(true);
    await expect(page.getByRole("button", { name: `Copy link to ${title}` })).toBeInViewport();
  });

  test("pages through many links, and steps back when the last page empties", async ({ page }) => {
    const many = Array.from({ length: 26 }, (_, index) =>
      share({
        id: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
        title: `Chat ${String(index + 1).padStart(2, "0")}`,
        created_at: `2026-12-03T10:${String(59 - index).padStart(2, "0")}:00Z`,
      }),
    );
    const sent = await openSharedChats(page, "OWNER", [
      ...many,
      share({ id: REVOKED_ID, title: "Old onboarding chat", status: "REVOKED" }),
    ]);
    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(table.getByRole("row")).toHaveCount(26); // a header and 25 links
    await expect(page.getByText("1 / 2")).toBeVisible();

    await page.getByRole("button", { name: "Next", exact: true }).click();
    await expect(table.getByRole("row", { name: /Chat 26/ })).toBeVisible();
    await expect(page.getByText("2 / 2")).toBeVisible();

    await (await rowMenu(page, "Chat 26")).getByRole("menuitem", { name: "Revoke…" }).click();
    await page.getByRole("button", { name: "Revoke link" }).click();
    await expect(page.getByRole("tab", { name: "Live 25" })).toBeVisible();
    await expect(table.getByRole("row", { name: /Chat 01/ })).toBeVisible();
    await expect(page.getByText("No live links.")).toHaveCount(0);

    await page.getByRole("button", { name: "Next", exact: true }).waitFor({ state: "detached" });
    await page.getByRole("tab", { name: "Revoked 2" }).click();
    await expect(table.getByRole("row", { name: /Old onboarding chat/ })).toBeVisible();
    expect(sent.lists.at(-1)?.searchParams.get("page")).toBe("1");
  });

  test("dims the rows on screen while the next page loads", async ({ page }) => {
    const many = Array.from({ length: 26 }, (_, index) =>
      share({
        id: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
        title: `Chat ${String(index + 1).padStart(2, "0")}`,
        created_at: `2026-12-03T10:${String(59 - index).padStart(2, "0")}:00Z`,
      }),
    );
    await openSharedChats(page, "OWNER", many);
    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(table.getByRole("row")).toHaveCount(26);

    let release = () => {};
    const released = new Promise<void>((resolve) => (release = resolve));
    await page.route(`**/api/v1/organizations/${TEST_ORG_ID}/shared-transcripts**page=2**`, async (route) => {
      await released;
      return route.fallback();
    });
    await page.getByRole("button", { name: "Next", exact: true }).click();
    await expect(page.locator("[data-stale=true]")).toHaveAttribute("aria-busy", "true");
    await expect(page.getByText("Loading…", { exact: true })).toBeVisible();

    release();
    await expect(page.locator("[data-stale=true]")).toHaveCount(0);
    await expect(table.getByRole("row")).toHaveCount(2);
  });

  test("a new tab starts on its first page", async ({ page }) => {
    const many = Array.from({ length: 26 }, (_, index) =>
      share({ id: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`, title: `Chat ${index + 1}` }),
    );
    const revoked = many.map((item, index) => ({
      ...item,
      id: `11111111-0000-4000-8000-${String(index).padStart(12, "0")}`,
      title: `Old chat ${index + 1}`,
      status: "REVOKED",
    }));
    const sent = await openSharedChats(page, "OWNER", [...many, ...revoked]);
    await page.getByRole("button", { name: "Next", exact: true }).click();
    await expect(page.getByText("2 / 2")).toBeVisible();
    await page.getByRole("tab", { name: "Revoked 26" }).click();
    await expect(page.getByText("1 / 2")).toBeVisible();
    await expect(page.getByRole("table", { name: "Shared chats" })).toContainText("Old chat 1");
    expect(sent.lists.at(-1)?.searchParams.get("page")).toBe("1");
  });

  test("a Member sees the section for their own shares, without sharer names", async ({ page }) => {
    await openSharedChats(page, "MEMBER", [share({ shared_by_me: true, shared_by_display: "member@example.com" })]);

    await expect(page.getByRole("heading", { name: "Shared chats" })).toBeVisible();
    await expect(page.getByText("The chats you have shared.", { exact: false })).toBeVisible();
    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(table).toContainText("Rotating API keys");
    await expect(table).not.toContainText("member@example.com");
  });

  test("a live share's title opens its link, and Copy copies it", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await openSharedChats(page, "OWNER", [share({})]);

    const url = `${new URL(page.url()).origin}/s/liveShareToken_0123456789abcdefghijklmnopqrstu`;
    await page.getByRole("button", { name: "Copy link to Rotating API keys" }).click();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(url);

    const open = page.getByRole("link", { name: "Rotating API keys (opens in a new tab)" });
    await expect(open).toHaveAttribute("href", url);
    await expect(open).toHaveAttribute("target", "_blank");
    await expect((await rowMenu(page, "Rotating API keys")).getByRole("menuitem")).toHaveText(["Rename", "Revoke…"]);
  });

  test("finds links by title", async ({ page }) => {
    const sent = await openSharedChats(page, "OWNER", [share({}), share({ id: REVOKED_ID, title: "Billing export" })]);

    await page.getByRole("searchbox", { name: "Search shared chats" }).fill("billing");
    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(table.getByRole("row")).toHaveCount(2);
    await expect(table).toContainText("Billing export");
    await expect.poll(() => sent.lists.at(-1)?.searchParams.get("q")).toBe("billing");

    await page.getByRole("searchbox", { name: "Search shared chats" }).fill("nothing like it");
    await expect(page.getByText("No links match “nothing like it”.")).toBeVisible();
  });

  test("a revoked share can be restored; a taken-down one can't", async ({ page }) => {
    const changes = await openSharedChats(page, "OWNER", [
      share({ status: "REVOKED", revoked_at: "2026-12-03T11:00:00Z", can_restore: true }),
      share({ id: REVOKED_ID, title: "Reported chat", status: "TAKEN_DOWN", revoked_at: "2026-12-03T11:00:00Z" }),
    ]);

    await page.getByRole("tab", { name: "Revoked 2" }).click();
    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(table).toContainText("Taken down");
    await expect(table).toContainText("A Platform Administrator took this link down. It can't be restored.");
    await expect(page.getByRole("button", { name: "Restore Reported chat" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Copy link to Rotating API keys" })).toHaveCount(0);
    await expect(table.getByRole("link")).toHaveCount(0);

    await page.getByRole("button", { name: "Restore Rotating API keys" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Restore link" }).click();

    await expect(page.getByRole("tab", { name: "Live 1" })).toBeVisible();
    await page.getByRole("tab", { name: "Live 1" }).click();
    await expect(page.getByRole("button", { name: "Copy link to Rotating API keys" })).toBeVisible();
    expect(changes.map(({ method, url }) => `${method} ${new URL(url).pathname.split("/").slice(-2).join("/")}`)).toEqual([
      `POST ${LIVE_ID}/restore`,
    ]);
  });

  test("a Member who lost access to the Agent can't restore their share", async ({ page }) => {
    await openSharedChats(page, "MEMBER", [
      share({
        shared_by_me: true,
        status: "REVOKED",
        revoked_at: "2026-12-03T11:00:00Z",
        revoked_by_me: true,
        can_restore: false,
      }),
    ]);

    await page.getByRole("tab", { name: "Revoked 1" }).click();
    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(table).toContainText("You no longer have access to share from this Agent, so you can't restore it.");
    await expect(page.getByRole("button", { name: "Restore Rotating API keys" })).toHaveCount(0);
  });

  test("a Member can't restore a share someone else revoked, and is told who can", async ({ page }) => {
    await openSharedChats(page, "MEMBER", [
      share({ shared_by_me: true, status: "REVOKED", revoked_at: "2026-12-03T11:00:00Z", can_restore: false }),
    ]);

    await page.getByRole("tab", { name: "Revoked 1" }).click();
    const table = page.getByRole("table", { name: "Shared chats" });
    await expect(table).toContainText(
      "Someone else revoked this link. Ask an Owner, an Admin or the Agent's owner to restore it.",
    );
    await expect(page.getByRole("button", { name: "Restore Rotating API keys" })).toHaveCount(0);
  });

  test("says when nothing has been shared", async ({ page }) => {
    await openSharedChats(page, "OWNER", []);

    await expect(page.getByText("No shared chats yet")).toBeVisible();
    await expect(page.getByRole("tab")).toHaveCount(0);
  });
});
