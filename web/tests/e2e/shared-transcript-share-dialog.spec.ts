import { expect, test, type Page, type Request } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { AgentDetailPage } from "../pages/agent-detail-page.po";

const SHARE_ID = "5a5a5a5a-5a5a-4a5a-8a5a-5a5a5a5a5a5a";
const TOKEN = "createdTranscriptToken_0123456789abcdefghij";

/** Web Chat message ids are UUIDs. */
const messageId = (index: number) => `0000000${index}-0000-4000-8000-000000000000`;

const previewMessages = [
  { id: messageId(0), from_agent: false, sender_label: "User 1", content: "Hi" },
  { id: messageId(1), from_agent: true, sender_label: "Maya", content: "Hello! How can I help?" },
  { id: messageId(2), from_agent: false, sender_label: "User 1", content: "My password is hunter2" },
  { id: messageId(3), from_agent: true, sender_label: "Maya", content: "I can't see passwords." },
  { id: messageId(4), from_agent: false, sender_label: "User 1", content: "Thanks!" },
].map((message, index) => ({ ...message, occurred_at: `2026-12-03T09:0${index}:00Z` }));

function sharedTranscript(title: string, messageCount: number) {
  return {
    id: SHARE_ID,
    agent_id: MOCK_AGENT_ID,
    title,
    platform_key: "web",
    message_count: messageCount,
    view_count: 0,
    created_at: "2026-12-03T10:00:00Z",
    revoked_at: null,
  };
}

/** Mocks the chat and the Shared Transcript endpoints; returns the requests the dialog sent. */
async function interceptSharing(
  page: Page,
  {
    ownName = "Ada Lovelace",
    shares = [],
    maxMessages = 500,
  }: { ownName?: string | null; shares?: Record<string, unknown>[]; maxMessages?: number } = {},
) {
  const sent: { create?: Record<string, unknown>; rename?: Record<string, unknown> } = {};

  await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {

    if (new URL(route.request().url()).pathname.endsWith("/details")) {

      await route.fallback();

      return;

    }
    const path = new URL(route.request().url()).pathname;
    const messages = previewMessages.map((message) => ({
      id: message.id,
      direction: message.from_agent ? "OUTBOUND" : "INBOUND",
      content: message.content,
      occurred_at: message.occurred_at,
      delivery_status: "SUCCEEDED",
      cancel_requested_at: null,
      error_message: null,
    }));
    await route.fulfill({
      status: 200,
      contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
      body: path.endsWith("/stream") ? ": keep-alive\n\n" : JSON.stringify(path.endsWith("/messages") ? messages : []),
    });
  });
  await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts/preview**", (route) =>
    route.fulfill({
      json: { messages: previewMessages, has_earlier: false, max_messages: maxMessages, own_name: ownName, shares },
    }),
  );
  await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts", async (route, request: Request) => {
    sent.create = request.postDataJSON();
    await route.fulfill({
      status: 201,
      json: { shared_transcript: sharedTranscript("Hello! How can I help?", 3), token: TOKEN, path: `/s/${TOKEN}` },
    });
  });
  await page.route(`**/api/v1/organizations/*/shared-transcripts/${SHARE_ID}`, async (route, request) => {
    sent.rename = request.postDataJSON();
    await route.fulfill({ json: sharedTranscript(String(sent.rename?.title), 3) });
  });
  return sent;
}

test.describe("Share a Web Chat thread", () => {
  test.use({ storageState: { cookies: [], origins: [] }, timezoneId: "UTC" });

  test.beforeEach(async ({ page }) => {
    const dataSupportPage = new DataSupport(page);
    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest();
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetAgentHealthRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
  });

  test("selects the latest messages that fit, and refuses a longer run", async ({ page }) => {
    const sent = await interceptSharing(page, { maxMessages: 3 });
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await page.getByRole("button", { name: "Share chat" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this chat" });
    await expect(dialog.getByText("3 of 5 messages selected.", { exact: false })).toBeVisible();
    await expect(dialog.getByRole("checkbox", { name: "Include message 2" })).not.toBeChecked();
    await expect(dialog.getByRole("checkbox", { name: "Include message 3" })).toBeChecked();

    await dialog.getByRole("checkbox", { name: "Include message 1" }).click();
    await expect(dialog.getByRole("alert")).toContainText("spans 5 messages; a share holds at most 3 in a row");
    await expect(dialog.getByRole("button", { name: "Create link" })).toBeDisabled();

    await dialog.getByRole("button", { name: "Select latest 3" }).click();
    await expect(dialog.getByRole("alert")).toHaveCount(0);
    await dialog.getByRole("button", { name: "Create link" }).click();
    await expect(page.getByRole("dialog", { name: "Share link ready" })).toBeVisible();
    expect(sent.create).toMatchObject({ first_message_id: messageId(2), last_message_id: messageId(4) });
  });

  test("shares a chosen range without an excluded message, under my name, then renames it", async ({ page }) => {
    const sent = await interceptSharing(page);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await page.getByRole("button", { name: "Share chat" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this chat" });
    await expect(dialog.getByText("My password is hunter2")).toBeVisible();
    await expect(dialog.getByText("5 of 5 messages selected.", { exact: false })).toBeVisible();

    await dialog.getByRole("checkbox", { name: "Include message 1" }).click();
    await dialog.getByRole("checkbox", { name: "Include message 3" }).click();
    await expect(dialog.getByText("3 of 5 messages selected.", { exact: false })).toBeVisible();
    await expect(dialog.getByLabel("Title (optional)")).toHaveAttribute("placeholder", "Hello! How can I help?");

    await dialog.getByRole("checkbox", { name: "Show my name, Ada Lovelace" }).click();
    await expect(dialog.getByText("Ada Lovelace", { exact: true }).first()).toBeVisible();

    await dialog.getByRole("button", { name: "Create link" }).click();

    const created = page.getByRole("dialog", { name: "Share link ready" });
    await expect(created.getByLabel("Share link")).toHaveValue(new RegExp(`/s/${TOKEN}$`));
    await expect(created.getByLabel("Share link")).not.toBeEditable();
    await expect(created.getByRole("button", { name: "Copy link" })).toBeVisible();
    expect(sent.create).toEqual({
      source: { kind: "WEB_CHAT_THREAD", thread_id: "main" },
      first_message_id: messageId(1),
      last_message_id: messageId(4),
      excluded_message_ids: [messageId(2)],
      included_message_ids: [messageId(1), messageId(3), messageId(4)],
      show_own_name: true,
    });

    await created.getByLabel("Title", { exact: true }).fill("Password help");
    await created.getByRole("button", { name: "Save title" }).click();
    await expect(page.getByText("Title saved")).toBeVisible();
    expect(sent.rename).toEqual({ title: "Password help" });
    await expect(created.getByRole("button", { name: "Save title" })).toBeDisabled();
  });

  test("copies the latest link shared before in one click, and older ones from a menu", async ({
    page,
    context,
    baseURL,
  }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.clock.setFixedTime(new Date("2026-12-04T18:00:00Z"));
    const earlier = (id: number, title: string, createdAt: string, viewCount: number) => ({
      ...sharedTranscript(title, 4),
      id: `${id}${SHARE_ID.slice(1)}`,
      created_at: createdAt,
      view_count: viewCount,
      agent_name: "Maya",
      path: `/s/earlierTranscriptToken${id}_0123456789abcdefghi`,
      status: "LIVE",
      can_restore: false,
      shared_by_display: "Ada Lovelace",
      shared_by_me: true,
      revoked_by_me: false,
    });
    const linkTo = (id: number) => `${baseURL}/s/earlierTranscriptToken${id}_0123456789abcdefghi`;
    await interceptSharing(page, {
      shares: [
        earlier(1, "API key rotation", "2026-12-04T16:42:00Z", 1),
        earlier(2, "API key rotation", "2026-12-03T09:02:00Z", 7),
        earlier(3, "First try", "2026-11-20T10:00:00Z", 0),
      ],
    });
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await page.getByRole("button", { name: "Share chat" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this chat" });
    const bar = dialog.getByRole("region", { name: "Shared before" });
    await expect(bar).toHaveText(/Shared 3 times before\. Latest today at 16:42\./);

    await bar.getByRole("button", { name: "Copy latest" }).click();
    await expect(page.getByText("Share link copied")).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(linkTo(1));

    await bar.getByRole("button", { name: "All links" }).click();
    const menu = page.getByRole("dialog", { name: "Links shared before" });
    await expect(menu.getByRole("listitem")).toHaveCount(3);
    await expect(menu.getByRole("listitem").nth(1)).toContainText("Yesterday, 09:02");
    await expect(menu.getByRole("listitem").nth(1)).toContainText("7 views · 4 messages · API key rotation");
    await expect(menu.getByRole("listitem").nth(2)).toContainText("20 Nov, 10:00");
    await expect(menu.getByRole("link", { name: "Open the link shared Yesterday, 09:02" })).toHaveAttribute(
      "href",
      linkTo(2),
    );
    await menu.getByRole("button", { name: "Copy the link shared Yesterday, 09:02" }).click();
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(linkTo(2));

    // An Agent Editor sees only their own shares, in Settings.
    await expect(menu.getByRole("link", { name: "Manage links" })).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/settings?tab=shared-chats`,
    );
  });

  test("offers one earlier link, and sends an Agent Owner to the Agent's Shared chats", async ({ page }) => {
    await page.clock.setFixedTime(new Date("2026-12-04T18:00:00Z"));
    await new DataSupport(page).agents.interceptGetAgentRequest({
      body: { ...mockAgent, allowed_actions: [...mockAgentAllowedActions, "agent.conversation.share"] },
    });
    await interceptSharing(page, {
      shares: [
        {
          ...sharedTranscript("API key rotation", 4),
          created_at: "2026-12-03T09:02:00Z",
          agent_name: "Maya",
          path: "/s/earlierTranscriptToken1_0123456789abcdefghi",
          status: "LIVE",
          can_restore: false,
          shared_by_display: "Ada Lovelace",
          shared_by_me: true,
          revoked_by_me: false,
        },
      ],
    });
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await page.getByRole("button", { name: "Share chat" }).click();
    const bar = page.getByRole("dialog", { name: "Share this chat" }).getByRole("region", { name: "Shared before" });
    await expect(bar).toHaveText(/Shared once before, yesterday at 09:02\./);
    await expect(bar.getByRole("button", { name: "Copy link" })).toBeVisible();

    await bar.getByRole("button", { name: "All links" }).click();
    const menu = page.getByRole("dialog", { name: "Links shared before" });
    await expect(menu.getByRole("listitem")).toHaveCount(1);
    await menu.getByRole("link", { name: "Manage links" }).click();
    await expect(page).toHaveURL(new RegExp(`/agents/${MOCK_AGENT_ID}\\?tab=shared-chats$`));
  });

  test("shows nothing shared before when there are no links", async ({ page }) => {
    await interceptSharing(page);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await page.getByRole("button", { name: "Share chat" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this chat" });
    await expect(dialog.getByText("My password is hunter2")).toBeVisible();
    await expect(dialog.getByRole("region", { name: "Shared before" })).toHaveCount(0);
  });

  test("selects a run with shift-click and needs at least one message", async ({ page }) => {
    await interceptSharing(page);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await page.getByRole("button", { name: "Share chat" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this chat" });
    await dialog.getByRole("button", { name: "Clear" }).click();
    await expect(dialog.getByText("No messages selected.")).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Create link" })).toBeDisabled();

    await dialog.getByRole("checkbox", { name: "Include message 2" }).click();
    await dialog.getByRole("checkbox", { name: "Include message 4" }).click({ modifiers: ["Shift"] });
    await expect(dialog.getByText("3 of 5 messages selected.", { exact: false })).toBeVisible();
    await expect(dialog.getByRole("checkbox", { name: "Include message 3" })).toBeChecked();
    await expect(dialog.getByRole("button", { name: "Create link" })).toBeEnabled();
  });

  test("shift-click while searching selects only the messages shown", async ({ page }) => {
    await interceptSharing(page);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await page.getByRole("button", { name: "Share chat" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this chat" });
    await dialog.getByRole("button", { name: "Clear" }).click();
    const search = dialog.getByRole("searchbox", { name: "Search messages" });
    await search.fill("maya");
    await expect(dialog.getByText("My password is hunter2")).toHaveCount(0);

    await dialog.getByRole("checkbox", { name: "Include message 2" }).click();
    await dialog.getByRole("checkbox", { name: "Include message 4" }).click({ modifiers: ["Shift"] });
    await expect(dialog.getByText("2 of 5 messages selected.", { exact: false })).toBeVisible();

    await search.fill("");
    await expect(dialog.getByRole("checkbox", { name: "Include message 3" })).not.toBeChecked();
    await expect(dialog.getByRole("button", { name: "Select all" })).toBeVisible();
  });

  test("can't show a name the profile doesn't have", async ({ page }) => {
    await interceptSharing(page, { ownName: null });
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await page.getByRole("button", { name: "Share chat" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this chat" });
    await expect(dialog.getByRole("checkbox", { name: "Show my name" })).toBeDisabled();
    await expect(dialog.getByText("Your profile has no name", { exact: false })).toBeVisible();
  });
});
