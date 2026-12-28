import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { mockCustomApiConnection } from "../fixtures/custom-api";
import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const OTHER_ORG_ID = "99999999-9999-4999-8999-999999999999";
const OTHER_AGENT_ID = "44444444-4444-4444-8444-444444444444";
const PATH = `/connect/${TEST_ORG_ID}/${MOCK_AGENT_ID}`;
const CARD = { name: /^(Connect|Replace)/ };

function agentSays(content: string, id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc") {
  return {
    id,
    direction: "OUTBOUND",
    content,
    occurred_at: "2026-12-10T10:00:00Z",
    delivery_status: "SUCCEEDED",
    cancel_requested_at: null,
    approval: null,
    error_message: null,
  };
}

type Saved = { url: string; body: Record<string, unknown> };

/** The Agent's Custom API connections: an isolated Inventory API already applied, and what gets saved. */
async function interceptConnections(page: Page): Promise<Saved[]> {
  const saved: Saved[] = [];
  const inventory = { ...mockCustomApiConnection, isolated: true, applied_isolated: true };
  await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/custom-api-connections**`, async (route) => {
    const request = route.request();
    if (request.method() === "GET") return route.fulfill({ json: [inventory] });
    const body = request.postDataJSON();
    saved.push({ url: request.url(), body });
    const connection = {
      ...inventory,
      id: "55555555-5555-4555-8555-000000000001",
      name: body.name ?? inventory.name,
      slug: String(body.name ?? inventory.slug)
        .toLowerCase()
        .replace(/\s+/g, "-"),
      base_url: body.base_url ?? inventory.base_url,
      auth_type: body.auth?.type ?? inventory.auth_type,
      headers: [],
      pending_apply: true,
    };
    return route.fulfill({ status: request.url().endsWith("/apply") ? 200 : 201, json: connection });
  });
  return saved;
}

test.describe("Web Chat connection link card", () => {
  test.use({ storageState: { cookies: [], origins: [] } });
  let data: DataSupport;
  let origin: string;
  let saved: Saved[];

  async function openChat(page: Page, messages: ReturnType<typeof agentSays>[], actions = mockAgentAllowedActions) {
    await data.agents.interceptGetAgentRequest({ body: { ...mockAgent, allowed_actions: actions } });
    // After the Agent's own stubs, which answer the connection list with none.
    saved = await interceptConnections(page);
    await data.agents.interceptWebChatHistory(messages);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);
  }

  test.beforeEach(async ({ page, baseURL }) => {
    origin = new URL(baseURL!).origin;
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.agents.interceptGetAgentsRequest();
    await data.agents.interceptGetAgentTemplateRequest();
    await data.agents.interceptGetAgentHealthRequest();
    await data.agents.interceptGetConversationChannelsRequest();
    await data.agents.interceptGetTemplatesRequest();
    await data.agents.interceptGetAgentConfigurationRequest();
    await data.agents.interceptGetModelsRequest();
  });

  test("a link to add a connection becomes a card whose Add key adds it in a dialog over the chat", async ({
    page,
  }) => {
    await openChat(page, [
      agentSays(
        `Add your FreeAPI key in Agent Barn; never paste it in chat:\n\n${origin}${PATH}?name=FreeAPI&base_url=https%3A%2F%2Fapi.freeapi.so`,
      ),
    ]);

    const card = page.getByRole("region", { name: "Connect FreeAPI" });
    await expect(card.getByText("FreeAPI", { exact: true })).toBeVisible();
    await expect(card.getByText("https://api.freeapi.so")).toBeVisible();
    await expect(card.getByText("You enter the key in Agent Barn, never in this chat.")).toBeVisible();
    // The card stands in for the link: the Agent's words stay, the raw URL does not.
    await expect(page.getByText("Add your FreeAPI key in Agent Barn; never paste it in chat:")).toBeVisible();
    await expect(page.getByText(`${origin}${PATH}`)).toHaveCount(0);
    await card.screenshot({ path: test.info().outputPath("connection-link-card.png") });
    await page.screenshot({ path: test.info().outputPath("connection-link-card-desktop.png") });

    await card.getByRole("button", { name: "Add key" }).click();
    const dialog = page.getByRole("dialog", { name: "Connect FreeAPI" });
    await expect(dialog.getByRole("heading", { name: "Add your FreeAPI key for Maya" })).toBeVisible();
    await expect(dialog.getByLabel("Connection name")).toHaveValue("FreeAPI");
    await expect(dialog.getByLabel("Allowed base URL")).toHaveValue("https://api.freeapi.so");
    await dialog.getByLabel("API token").fill("fixture-token");
    await dialog.evaluate((element) => Promise.all(element.getAnimations().map((animation) => animation.finished)));
    await page.screenshot({ path: test.info().outputPath("connection-link-dialog-desktop.png") });
    await dialog.getByRole("button", { name: "Save key" }).click();

    await expect(dialog.getByText("Close this and tell Maya it's saved.")).toBeVisible();
    expect(saved).toHaveLength(1);
    expect(saved[0].url).toMatch(/custom-api-connections$/);
    expect(saved[0].body).toMatchObject({
      name: "FreeAPI",
      base_url: "https://api.freeapi.so",
      isolated: true,
      auth: { type: "bearer", token: "fixture-token" },
    });
    await expect(page).toHaveURL(/tab=chat/);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
  });

  test("a link without a name makes a card whose dialog starts empty", async ({ page }) => {
    await openChat(page, [agentSays(`Add the connection here:\n\n${origin}${PATH}`)]);

    await page.getByRole("region", { name: "Connect an API" }).getByRole("button", { name: "Add key" }).click();
    const dialog = page.getByRole("dialog", { name: "Connect an API" });
    await expect(dialog.getByRole("heading", { name: "Add your API key for Maya" })).toBeVisible();
    await expect(dialog.getByLabel("Connection name")).toHaveValue("");
  });

  test("a replace link is labelled Replace key and replaces that connection's key", async ({ page }) => {
    await openChat(page, [agentSays(`Replace the key here:\n\n${origin}${PATH}?connection=inventory-api`)]);

    const card = page.getByRole("region", { name: "Replace the inventory-api key" });
    await expect(card.getByRole("button", { name: "Add key" })).toHaveCount(0);
    await card.getByRole("button", { name: "Replace key" }).click();
    const dialog = page.getByRole("dialog", { name: "Replace the inventory-api key" });
    await expect(dialog.getByRole("heading", { name: "Replace the Inventory API key for Maya" })).toBeVisible();
    await dialog.getByLabel("API token").fill("fixture-rotated");
    await dialog.getByRole("button", { name: "Save key" }).click();
    await expect(dialog.getByText("Close this and tell Maya it's saved.")).toBeVisible();
    expect(saved[0].url).toMatch(/\/55555555-5555-4555-8555-555555555555\/apply$/);
    expect(saved[0].body).toMatchObject({ isolated: true, restart: false, auth: { token: "fixture-rotated" } });
  });

  test("the card and its dialog carry nothing but the connection's name, base URL or ID", async ({ page }) => {
    await openChat(page, [
      agentSays(
        `${origin}${PATH}?name=Billing&base_url=https%3A%2F%2Fuser%3Asecret-pass%40api.billing.test%2Fv1&token=sk-should-not-travel`,
      ),
    ]);

    const card = page.getByRole("region", { name: "Connect Billing" });
    await expect(card.getByText("https://api.billing.test/v1")).toBeVisible();
    await expect(card).not.toContainText("secret-pass");
    await card.getByRole("button", { name: "Add key" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByLabel("Allowed base URL")).toHaveValue("https://api.billing.test/v1");
    await expect(dialog).not.toContainText("sk-should-not-travel");
  });

  test("someone who cannot manage the Agent's secrets is told so in the dialog", async ({ page }) => {
    await openChat(
      page,
      [agentSays(`${origin}${PATH}?name=FreeAPI`)],
      mockAgentAllowedActions.filter((action) => action !== "agent.secret.manage"),
    );

    await page.getByRole("region", { name: "Connect FreeAPI" }).getByRole("button", { name: "Add key" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("alert")).toContainText("You don't have permission to add connections to Maya");
    await expect(dialog.getByLabel("API token")).toHaveCount(0);
    await expect(dialog.getByRole("link", { name: "Go to your dashboard" })).toHaveCount(0);
  });

  test("a link inside the Agent's own words keeps them and still gets a card", async ({ page }) => {
    await openChat(page, [agentSays(`[Add your FreeAPI key](${origin}${PATH}?name=FreeAPI) in Agent Barn.`)]);

    await expect(page.getByRole("link", { name: "Add your FreeAPI key" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Connect FreeAPI" })).toBeVisible();
  });

  test("links to another Agent, Organization or host stay plain links", async ({ page }) => {
    const elsewhere = [
      `${origin}/connect/${TEST_ORG_ID}/${OTHER_AGENT_ID}?name=Other`,
      `${origin}/connect/${OTHER_ORG_ID}/${MOCK_AGENT_ID}?name=Other`,
      `https://elsewhere.example.com${PATH}?name=Other`,
    ];
    await openChat(
      page,
      elsewhere.map((link, index) => agentSays(link, `cccccccc-cccc-4ccc-8ccc-cccccccccc0${index}`)),
    );

    for (const link of elsewhere) await expect(page.getByText(link)).toBeVisible();
    await expect(page.getByRole("region", CARD)).toHaveCount(0);
  });

  test("replies without a connection link render as before", async ({ page }) => {
    await openChat(page, [agentSays("All set. The report is attached.")]);

    await expect(page.getByText("All set. The report is attached.")).toBeVisible();
    await expect(page.getByRole("region", CARD)).toHaveCount(0);
  });

  test("the card and its dialog fit a phone without sideways scrolling", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openChat(page, [
      agentSays(
        `Add your key here:\n\n${origin}${PATH}?name=Inventory%20management%20service&base_url=https%3A%2F%2Finventory.internal.example.com%2Fapi%2Fv2`,
      ),
    ]);

    const card = page.getByRole("region", { name: "Connect Inventory management service" });
    await expect(card.getByRole("button", { name: "Add key" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await card.evaluate((element) => element.scrollIntoView({ block: "center" }));
    await page.screenshot({ path: test.info().outputPath("connection-link-card-phone.png") });

    await card.getByRole("button", { name: "Add key" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByLabel("API token")).toBeVisible();
    const box = await dialog.boundingBox();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(390);
    await dialog.evaluate((element) => Promise.all(element.getAnimations().map((animation) => animation.finished)));
    await page.screenshot({ path: test.info().outputPath("connection-link-dialog-phone.png") });
  });
});
