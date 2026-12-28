import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { listResponse } from "../support/shared-transcript-list";

const LIVE_ID = "8d8d8d8d-8d8d-4d8d-8d8d-8d8d8d8d8d8d";
const REVOKED_ID = "9e9e9e9e-9e9e-4e9e-8e9e-9e9e9e9e9e9e";

const shares = [
  {
    id: LIVE_ID,
    agent_id: MOCK_AGENT_ID,
    agent_name: mockAgent.name,
    title: "Acme #support, Monday",
    platform_key: "slack",
    message_count: 12,
    view_count: 3,
    created_at: "2026-12-03T10:00:00Z",
    revoked_at: null,
    status: "LIVE",
    shared_by_display: "admin@example.com",
    shared_by_me: false,
    revoked_by_me: false,
    can_restore: false,
    path: "/s/agentShareToken_0123456789abcdefghijklmnopqrstu",
  },
  {
    id: REVOKED_ID,
    agent_id: MOCK_AGENT_ID,
    agent_name: mockAgent.name,
    title: "Old onboarding chat",
    platform_key: "web",
    message_count: 4,
    view_count: 9,
    created_at: "2026-12-01T10:00:00Z",
    revoked_at: "2026-12-02T10:00:00Z",
    status: "REVOKED",
    shared_by_display: "member@example.com",
    shared_by_me: true,
    revoked_by_me: false,
    can_restore: false,
    path: "/s/oldShareToken_0123456789abcdefghijklmnopqrstuv",
  },
];

/** Opens the Agent page on a tab; returns the list requests and the changes sent. */
async function openAgent(page: Page, allowedActions: string[], tab: string) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  await data.agents.interceptGetAgentRequest({ body: { ...mockAgent, allowed_actions: allowedActions } });
  await data.agents.interceptGetAgentTemplateRequest();
  await data.agents.interceptGetAgentHealthRequest();
  await data.agents.interceptGetTemplatesRequest();
  await data.agents.interceptGetAgentConfigurationRequest();
  await data.agents.interceptGetModelsRequest();

  let list = shares;
  const sent = { lists: [] as URL[], changes: [] as string[] };
  await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/shared-transcripts?**`, (route) => {
    sent.lists.push(new URL(route.request().url()));
    return route.fulfill({ json: listResponse(list, new URL(route.request().url())) });
  });
  await page.route(`**/api/v1/organizations/${TEST_ORG_ID}/shared-transcripts/*`, (route) => {
    const request = route.request();
    const id = new URL(request.url()).pathname.split("/").at(-1);
    sent.changes.push(`${request.method()} ${id}`);
    list = list.map((item) =>
      item.id === id ? { ...item, status: "REVOKED", revoked_at: "2026-12-03T11:00:00Z", can_restore: true } : item,
    );
    return route.fulfill({ status: 204 });
  });

  await page.clock.setFixedTime(new Date("2026-12-10T12:00:00Z"));
  await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=${tab}`);
  return sent;
}

const OWNER = [...mockAgentAllowedActions, "agent.conversation.share"];

test.describe("An Agent's Shared chats", () => {
  test.use({ storageState: { cookies: [], origins: [] }, timezoneId: "UTC" });

  test("an Agent Owner sees every share of the Agent and revokes one someone else made", async ({ page }) => {
    const sent = await openAgent(page, OWNER, "shared-chats");

    const table = page.getByRole("table", { name: "Shared chats" });
    // The Agent's own page: no Agent name, and always who shared it.
    const row = table.getByRole("row", { name: /Acme #support, Monday/ });
    await expect(row).toContainText("Slack · 12 messages");
    await expect(row).not.toContainText(mockAgent.name);
    await expect(row).toContainText("3 Dec, 10:00");
    await expect(row).toContainText("by admin@example.com");
    expect(sent.lists[0].pathname).toBe(
      `/api/v1/organizations/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/shared-transcripts`,
    );

    await page.getByRole("tab", { name: "Revoked 1" }).click();
    await expect(table.getByRole("row", { name: /Old onboarding chat/ })).toContainText("by you");
    await page.getByRole("tab", { name: "Live 1" }).click();

    await page.getByRole("button", { name: "More actions for Acme #support, Monday" }).click();
    await page.getByRole("menuitem", { name: "Revoke…" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Revoke link" }).click();

    await expect(page.getByText("No live links.")).toBeVisible();
    expect(sent.changes).toEqual([`DELETE ${LIVE_ID}`]);
  });

  test("an Editor has no Shared chats tab", async ({ page }) => {
    await openAgent(page, mockAgentAllowedActions, "about");

    await expect(page.getByRole("link", { name: "Conversations" }).first()).toBeVisible();
    await expect(page.getByRole("link", { name: "Shared chats" })).toHaveCount(0);
  });
});
