import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import {
  MOCK_AGENT_ID,
  mockAgent,
  mockAssignedMember,
  mockShareSettingsAll,
  mockShareSettingsRestricted,
} from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { org } from "../pages/data-support/organization-data-support.po";

const SALES_ID = "66666666-6666-4666-8666-666666666661";
const LAWYER_ID = "66666666-6666-4666-8666-666666666662";
const NEW_BOT_ID = "66666666-6666-4666-8666-666666666663";

const parent = { ...mockAgent, name: "Front Desk", agent_type: "hermes", status: "STOPPED", parent_agent_id: null };
const bot = (id: string, name: string) => ({ ...parent, id, name, parent_agent_id: MOCK_AGENT_ID });
const sales = bot(SALES_ID, "Sales");
const lawyer = bot(LAWYER_ID, "Lawyer");
const openclawParent = { ...parent, agent_type: "openclaw", approval_mode: "auto" };
const openclawBots = [sales, lawyer].map((entry) => ({ ...entry, agent_type: "openclaw", approval_mode: "auto" }));

async function setUp(page: Page, agent: typeof parent = parent, bots: unknown[] = [sales, lawyer]) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  await data.agents.interceptGetAgentsRequest({ body: { items: [agent], page: 1, page_size: 15, total: 1 } });
  await data.agents.interceptGetAgentRequest({ body: agent });
  await data.agents.interceptGetAgentRequest({ agentId: SALES_ID, body: sales });
  await data.agents.interceptGetAgentRequest({ agentId: NEW_BOT_ID, body: bot(NEW_BOT_ID, "Researcher") });
  await data.agents.interceptGetAgentHealthRequest();
  await data.agents.interceptGetAgentHealthRequest({ agentId: SALES_ID });
  await data.agents.interceptGetAgentConfigurationRequest();
  await data.agents.interceptGetTemplatesRequest();
  await data.agents.interceptGetModelsRequest();
  await data.agents.interceptNameSuggestionRequest();
  await data.agents.interceptGetConversationChannelsRequest();
  await data.costs.interceptAgentCosts(MOCK_AGENT_ID);
  await data.costs.interceptAgentCosts(SALES_ID);
  const created: unknown[] = [];
  await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/bots`, async (route) => {
    if (route.request().method() === "POST") {
      created.push(route.request().postDataJSON());
      await route.fulfill({ status: 201, json: bot(NEW_BOT_ID, "Researcher") });
      return;
    }
    await route.fulfill({ json: bots });
  });
  return { data, created };
}

const goto = (page: Page, agentId = MOCK_AGENT_ID, search = "") =>
  page.goto(`/dashboard/${TEST_ORG_ID}/agents/${agentId}${search}`);
const switcher = (page: Page) => page.getByRole("button", { name: /^Switch bot/ });

async function openNewBot(page: Page) {
  await switcher(page).click();
  await page.getByRole("menuitem", { name: "New bot" }).click();
  await expect(page.getByRole("heading", { name: "Add a bot" })).toBeVisible();
  await page.getByLabel("Bot name").fill("Researcher");
  await page.getByRole("combobox", { name: "Template", exact: true }).click();
  await page.getByRole("option", { name: "General Purpose · v1" }).click();
}

test.describe("Agent Bots switcher", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("lists the parent as main, then its bots", async ({ page }) => {
    await setUp(page);
    await goto(page);

    await expect(switcher(page)).toContainText("Main");
    await switcher(page).click();

    const items = page.getByRole("menuitem");
    await expect(items.filter({ hasText: "Front Desk" })).toContainText("main");
    await expect(items.filter({ hasText: "Sales" })).toBeVisible();
    await expect(items.filter({ hasText: "Lawyer" })).toBeVisible();
  });

  test("switching to a bot keeps the current tab", async ({ page }) => {
    await setUp(page);
    await goto(page, MOCK_AGENT_ID, "?tab=activity");

    await switcher(page).click();
    await page.getByRole("menuitem").filter({ hasText: "Sales" }).click();

    await expect(page).toHaveURL(new RegExp(`/agents/${SALES_ID}\\?tab=activity`));
  });

  test("on a bot the path shows its parent and the bot", async ({ page }) => {
    await setUp(page);
    await goto(page, SALES_ID);

    await expect(page.getByRole("button", { name: "Switch agent. Current: Front Desk" })).toBeVisible();
    await expect(switcher(page)).toContainText("Sales");
  });

  test("an OpenClaw parent lists itself as main, then its bots", async ({ page }) => {
    await setUp(page, openclawParent, openclawBots);
    await goto(page);

    await expect(switcher(page)).toContainText("Main");
    await switcher(page).click();

    const items = page.getByRole("menuitem");
    await expect(items.filter({ hasText: "Front Desk" })).toContainText("main");
    await expect(items.filter({ hasText: "Sales" })).toBeVisible();
    await expect(page.getByRole("menuitem", { name: "New bot" })).toBeVisible();
  });

  test("someone who cannot edit the parent is not offered a new bot", async ({ page }) => {
    await setUp(page, { ...parent, allowed_actions: ["agent.read"] });
    await goto(page);

    await switcher(page).click();

    await expect(page.getByRole("menuitem", { name: "New bot" })).toHaveCount(0);
  });

  test("the switcher says how many of the five bots the parent holds", async ({ page }) => {
    await setUp(page);
    await goto(page);

    await switcher(page).click();

    await expect(page.getByRole("menu")).toContainText("2 of 5");
  });

  test("the organization's own bot limit sets how many bots the parent may hold", async ({ page }) => {
    const { data } = await setUp(page);
    await data.organizations.interceptGetOrganization({ organization: org({ id: TEST_ORG_ID, bot_limit: 2 }) });
    await goto(page);

    await switcher(page).click();

    await expect(page.getByRole("menu")).toContainText("2 of 2");
    await expect(page.getByRole("menuitem", { name: "New bot (2 max)" })).toHaveAttribute("aria-disabled", "true");
  });

  test("a parent with five bots cannot add another", async ({ page }) => {
    const five = [1, 2, 3, 4, 5].map((n) => bot(`66666666-6666-4666-8666-66666666670${n}`, `Bot ${n}`));
    await setUp(page, parent, five);
    await goto(page);

    await switcher(page).click();

    await expect(page.getByRole("menuitem", { name: /New bot/ })).toHaveAttribute("aria-disabled", "true");
  });
});

test.describe("New bot dialog", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("says which of the five bots this is, and that bots share the parent's memory", async ({ page }) => {
    const GIB = 1024 ** 3;
    const sized = {
      ...parent,
      agent_size: {
        id: "77777777-7777-4777-8777-777777777777",
        name: "Default",
        cpu_request_millicores: 250,
        cpu_limit_millicores: 1000,
        memory_request_bytes: GIB / 2,
        memory_limit_bytes: GIB,
        is_default: true,
      },
    };
    await setUp(page, sized);
    await goto(page);

    await openNewBot(page);

    const allowance = page.getByTestId("bot-allowance");
    await expect(allowance).toContainText("Bot 3 of 5. Bots don't count toward your agent limit");
    await expect(allowance).toContainText("share Front Desk's memory (1 GiB)");
  });

  test("adds a bot to a stopped parent without restarting it", async ({ page }) => {
    const { created } = await setUp(page);
    await goto(page);

    await openNewBot(page);
    await expect(page.getByRole("radiogroup", { name: "Runtime" })).toHaveCount(0);
    await page.getByRole("button", { name: "Add bot" }).click();

    await expect(page).toHaveURL(new RegExp(`/agents/${NEW_BOT_ID}`));
    expect(created[0]).toMatchObject({ name: "Researcher", template_key: expect.any(String), approval_mode: "auto" });
    expect(created[0]).not.toHaveProperty("agent_type");
    expect(created[0]).not.toHaveProperty("file_sync_enabled");
  });

  test("adding a bot to a running parent stops and restarts it", async ({ page }) => {
    const running = { ...parent, status: "RUNNING" };
    const { data, created } = await setUp(page, running);
    await data.agents.interceptStopAgentRequest({ body: { ...running, status: "STOPPED" } });
    await data.agents.interceptStartAgentRequest({ body: running });
    await goto(page);
    const stop = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/stop`);
    const start = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/start`);

    await openNewBot(page);
    await page.getByRole("button", { name: "Add & Restart" }).click();

    await stop;
    await start;
    await expect(page).toHaveURL(new RegExp(`/agents/${NEW_BOT_ID}`));
    expect(created).toHaveLength(1);
  });

  test("a running parent needs permission to restart", async ({ page }) => {
    await setUp(page, { ...parent, status: "RUNNING", allowed_actions: ["agent.read", "agent.update"] });
    await goto(page);

    await openNewBot(page);

    await expect(page.getByRole("button", { name: "Add & Restart" })).toBeDisabled();
    await expect(page.getByText("You need permission to restart Front Desk.")).toBeVisible();
  });

  test("a bot on an OpenClaw parent has its own command approval choice", async ({ page }) => {
    const { created } = await setUp(page, { ...openclawParent, approval_mode: "manual" }, openclawBots);
    await goto(page);
    await expect(page.getByText("Manual — For now OpenClaw can't ask in Workflows")).toBeVisible();

    await openNewBot(page);
    const approval = page.getByRole("combobox", { name: "Command approval" });
    await expect(approval).toHaveText("Automatic");
    await expect(page.getByText(/^Manual must be on for/)).toHaveCount(0);
    await approval.click();
    await expect(page.getByRole("option")).toHaveText(["Automatic", "Manual", "Off"]);
    await page.getByRole("option", { name: "Manual" }).click();
    await expect(page.getByRole("dialog").getByText("For now OpenClaw can't ask in Workflows")).toBeVisible();
    await approval.click();
    await page.getByRole("option", { name: "Off" }).click();
    await page.getByRole("button", { name: "Add bot" }).click();

    await expect(page).toHaveURL(new RegExp(`/agents/${NEW_BOT_ID}`));
    expect(created[0]).toMatchObject({ name: "Researcher", approval_mode: "off" });
    expect(created[0]).not.toHaveProperty("agent_type");
  });

  test("a manual parent makes the new bot manual", async ({ page }) => {
    const { created } = await setUp(page, { ...parent, approval_mode: "manual" });
    await goto(page);

    await openNewBot(page);
    await expect(page.getByRole("combobox", { name: "Command approval" })).toBeDisabled();
    await page.getByRole("button", { name: "Add bot" }).click();

    await expect(page).toHaveURL(new RegExp(`/agents/${NEW_BOT_ID}`));
    expect(created[0]).toMatchObject({ approval_mode: "manual" });
  });
});

test.describe("Bot pages", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  const running = { ...parent, status: "RUNNING" };
  const runningSales = { ...sales, status: "RUNNING" };
  const agentHref = (id: string, suffix = "") => `/dashboard/${TEST_ORG_ID}/agents/${id}${suffix}`;
  const panel = (page: Page, name: string) => page.getByRole("navigation", { name, exact: true });
  const lifecycle = (page: Page) => page.getByTestId("agent-lifecycle-menu");
  const POD_LINKS = [
    ["Logs", "?tab=logs"],
    ["File sync", "?tab=file-sync"],
    ["Resource usage", "?tab=resource-usage"],
    ["Restore points", "/configuration?section=restore"],
    // Size is in Profile, the configuration's first section, so its address names none.
    ["Size", "/configuration"],
  ];

  test("a bot's sections are its own and pod-wide pages link to the parent", async ({ page }) => {
    await setUp(page);
    await goto(page, SALES_ID);

    const nav = panel(page, "Sales");
    await expect(nav.getByRole("link", { name: "Tool calls" })).toHaveAttribute(
      "href",
      agentHref(SALES_ID, "?tab=tool-calls"),
    );
    await expect(nav.getByText("Shared by every bot")).toBeVisible();
    for (const [name, suffix] of POD_LINKS) {
      await expect(nav.getByRole("link", { name, exact: true })).toHaveAttribute(
        "href",
        agentHref(MOCK_AGENT_ID, suffix),
      );
    }
  });

  test("a Hermes parent keeps the same pod-wide group, on itself", async ({ page }) => {
    await setUp(page);
    await goto(page);

    const nav = panel(page, "Front Desk");
    await expect(nav.getByText("Shared by every bot")).toBeVisible();
    await expect(nav.getByRole("link", { name: "Logs", exact: true })).toHaveAttribute(
      "href",
      agentHref(MOCK_AGENT_ID, "?tab=logs"),
    );
  });

  test("an OpenClaw parent keeps the same pod-wide group, on itself", async ({ page }) => {
    await setUp(page, openclawParent, openclawBots);
    await goto(page);

    const nav = panel(page, "Front Desk");
    await expect(nav.getByText("Shared by every bot")).toBeVisible();
    for (const [name, suffix] of POD_LINKS) {
      await expect(nav.getByRole("link", { name, exact: true })).toHaveAttribute(
        "href",
        agentHref(MOCK_AGENT_ID, suffix),
      );
    }
  });

  test("a pod-wide tab opened on a bot falls back to its Overview", async ({ page }) => {
    await setUp(page);
    await goto(page, SALES_ID, "?tab=logs");

    await expect(panel(page, "Sales").getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
  });

  test("a bot's Activity does not ask for the pod's diagnostics", async ({ page }) => {
    await setUp(page);
    const asked: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes(`/agents/${SALES_ID}/diagnostics`)) asked.push(request.url());
    });
    await goto(page, SALES_ID, "?tab=activity");

    await expect(panel(page, "Sales").getByRole("link", { name: "Activity", exact: true })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await page.waitForTimeout(1_000);
    expect(asked).toEqual([]);
  });

  test("Pause on a bot stops its parent", async ({ page }) => {
    const { data } = await setUp(page, running);
    await data.agents.interceptGetAgentRequest({ agentId: SALES_ID, body: runningSales });
    await data.agents.interceptStopAgentRequest({ body: { ...running, status: "STOPPED" } });
    await goto(page, SALES_ID);
    const stop = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/stop`);

    await lifecycle(page).getByRole("button", { name: "Pause" }).click();

    await stop;
  });

  test("a bot offers no lifecycle actions without restart rights on its parent", async ({ page }) => {
    await setUp(page, { ...parent, allowed_actions: ["agent.read", "activity.read"] });
    await goto(page, SALES_ID);

    await expect(page.getByTestId("agent-runtime-chip")).toBeVisible();
    await expect(lifecycle(page)).toHaveCount(0);
  });

  test("Apply & Restart on a bot restarts its parent", async ({ page }) => {
    const { data } = await setUp(page, running);
    await data.agents.interceptGetAgentRequest({ agentId: SALES_ID, body: runningSales });
    await data.agents.interceptGetAgentConfigurationRequest({ agentId: SALES_ID });
    await data.agents.interceptStopAgentRequest({ body: { ...running, status: "STOPPED" } });
    await data.agents.interceptStartAgentRequest({ body: running });
    await data.agents.interceptUpdateAgentRequest({ agentId: SALES_ID, body: runningSales });
    const onBot: string[] = [];
    page.on("request", (request) => {
      if (/\/agents\/[^/]+\/(stop|start)$/.test(request.url()) && request.url().includes(SALES_ID)) {
        onBot.push(request.url());
      }
    });
    await goto(page, SALES_ID, "/configuration?section=profile");
    const stop = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/stop`);
    const save = page.waitForRequest(
      (request) => request.method() === "PATCH" && request.url().endsWith(`/agents/${SALES_ID}`),
    );
    const start = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/start`);

    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await page.getByLabel("Agent name").fill("Sales desk");
    const footer = page.locator('section[aria-label="Profile"] footer');
    await footer.getByRole("button", { name: "Apply & Restart", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply & Restart", exact: true }).click();

    await stop;
    expect((await save).postDataJSON()).not.toHaveProperty("max_turns");
    await start;
    expect(onBot).toEqual([]);
  });

  test("Apply & Restart on a bot in error restarts its running parent", async ({ page }) => {
    const erroredSales = { ...sales, status: "ERROR" };
    const { data } = await setUp(page, running);
    await data.agents.interceptGetAgentRequest({ agentId: SALES_ID, body: erroredSales });
    await data.agents.interceptGetAgentConfigurationRequest({ agentId: SALES_ID });
    await data.agents.interceptStopAgentRequest({ body: { ...running, status: "STOPPED" } });
    await data.agents.interceptStartAgentRequest({ body: running });
    await data.agents.interceptUpdateAgentRequest({ agentId: SALES_ID, body: erroredSales });
    await goto(page, SALES_ID, "/configuration?section=profile");
    const stop = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/stop`);
    const start = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/start`);

    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await page.getByLabel("Agent name").fill("Sales desk");
    const footer = page.locator('section[aria-label="Profile"] footer');
    await footer.getByRole("button", { name: "Apply & Restart", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply & Restart", exact: true }).click();

    await stop;
    await start;
  });

  test("a bot in error under a stopped parent applies without a restart", async ({ page }) => {
    const erroredSales = { ...sales, status: "ERROR" };
    const { data } = await setUp(page, { ...parent, status: "ERROR" });
    await data.agents.interceptGetAgentRequest({ agentId: SALES_ID, body: erroredSales });
    await data.agents.interceptGetAgentConfigurationRequest({ agentId: SALES_ID });
    await data.agents.interceptUpdateAgentRequest({ agentId: SALES_ID, body: erroredSales });
    await goto(page, SALES_ID, "/configuration?section=profile");

    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await expect(
      page.locator('section[aria-label="Profile"] footer').getByRole("button", { name: "Apply", exact: true }),
    ).toBeVisible();
  });

  test("saving credentials on a running bot restarts its parent", async ({ page }) => {
    const { data } = await setUp(page, running);
    await data.agents.interceptGetAgentRequest({
      agentId: SALES_ID,
      body: {
        ...runningSales,
        secrets: [{ provider: "github", secret_name: "GitHub credential", source: "agent_secret" }],
      },
    });
    await data.agents.interceptGetAgentConfigurationRequest({ agentId: SALES_ID });
    await data.agents.interceptGetCustomApiConnectionsRequest(SALES_ID);
    await data.agents.interceptStopAgentRequest({ body: { ...running, status: "STOPPED" } });
    await data.agents.interceptStartAgentRequest({ body: running });
    await data.agents.interceptUpdateAgentRequest({ agentId: SALES_ID, body: runningSales });
    await goto(page, SALES_ID, "/configuration?section=keys");
    const stop = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/stop`);
    const save = page.waitForRequest(
      (request) => request.method() === "PATCH" && request.url().endsWith(`/agents/${SALES_ID}`),
    );
    const start = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/start`);

    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await page.locator("summary").filter({ hasText: "GitHub" }).click();
    await page.getByRole("button", { name: "Replace credential" }).click();
    await page.getByPlaceholder("github_pat_… or ghp_…").fill("fixture-token");
    await page.getByPlaceholder("owner-or-org").fill("fixture-org");
    await page.getByRole("button", { name: "Apply & Restart", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply & Restart", exact: true }).click();

    await stop;
    expect((await save).postDataJSON()).toMatchObject({ restart: false });
    await start;
  });

  test("restarting for a pending model on a bot restarts its parent", async ({ page }) => {
    const { data } = await setUp(page, running);
    await data.agents.interceptGetAgentRequest({
      agentId: SALES_ID,
      body: { ...runningSales, pending_model: "openai/gpt-next" },
    });
    await data.agents.interceptStopAgentRequest({ body: { ...running, status: "STOPPED" } });
    await data.agents.interceptStartAgentRequest({ body: running });
    await goto(page, SALES_ID);
    const stop = page.waitForRequest(`**/agents/${MOCK_AGENT_ID}/stop`);

    await page.getByTestId("agent-pending-model-restart").click();

    await stop;
  });

  test("a bot's settings leave out pod-wide controls and the turn limit", async ({ page }) => {
    const { data } = await setUp(page);
    await data.agents.interceptGetAgentConfigurationRequest({ agentId: SALES_ID });
    await goto(page, SALES_ID, "/configuration?section=profile");

    await expect(page.getByRole("button", { name: "Edit", exact: true })).toBeVisible();
    await expect(panel(page, "Sales").getByRole("link", { name: "Restore points" })).toHaveCount(0);
    await expect(page.getByTestId("agent-size-tile")).toHaveCount(0);

    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await expect(page.getByLabel("Agent name")).toBeVisible();
    await expect(page.getByLabel("Turn limit")).toHaveCount(0);
  });

  test("the switcher shows a bot the pod is not serving", async ({ page }) => {
    const { data } = await setUp(page, running, [runningSales, lawyer]);
    await data.agents.interceptGetAgentHealthRequest({
      agentId: SALES_ID,
      body: { status: "error", reason: "This Bot could not start." },
    });
    await goto(page);

    await switcher(page).click();

    await expect(
      page.getByRole("menuitem").filter({ hasText: "Sales" }).getByRole("img", { name: "Disconnected" }),
    ).toBeVisible();
  });
});

test.describe("Home with bots", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  const openHome = async (page: Page, bots: unknown[], agent: typeof parent = parent, query = "") => {
    const { data } = await setUp(page, agent, bots);
    await data.organizations.interceptGetOrganizationLlmBudget();
    const everyone = [agent, ...bots];
    const listsBots = (url: URL) =>
      url.pathname.endsWith("/agents/summaries") && url.searchParams.get("include_bots") === "true";
    await page.route(listsBots, async (route) => {
      await route.fulfill({ json: { items: everyone, page: 1, page_size: 100, total: everyone.length } });
    });
    const botRequests: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "GET" && /\/agents\/[^/]+\/bots$/.test(new URL(request.url()).pathname)) {
        botRequests.push(request.url());
      }
    });
    await page.goto(`/dashboard/${TEST_ORG_ID}${query}`);
    return { card: page.getByRole("link", { name: "View Front Desk" }), botRequests };
  };

  test("a parent's card counts its bots and flags one needing attention", async ({ page }) => {
    const { card } = await openHome(page, [sales, { ...lawyer, status: "ERROR" }]);

    await expect(card).toContainText("2 bots");
    await expect(card).toContainText("1 needs attention");
  });

  test("one healthy bot reads in the singular with no flag", async ({ page }) => {
    const { card } = await openHome(page, [sales]);

    await expect(card).toContainText("1 bot");
    await expect(card).not.toContainText("needs attention");
  });

  test("an OpenClaw parent's card counts its bots", async ({ page }) => {
    const { card } = await openHome(page, openclawBots, openclawParent);

    await expect(card).toContainText("2 bots");
  });

  test("a parent with no bots shows no count", async ({ page }) => {
    const { card } = await openHome(page, []);

    await expect(card).toBeVisible();
    await expect(card).not.toContainText(/\d bots?/);
  });

  test("home reads every bot in one list rather than per card", async ({ page }) => {
    const { card, botRequests } = await openHome(page, [sales, lawyer]);

    await expect(card).toContainText("2 bots");
    expect(botRequests).toEqual([]);
  });

  test("a parent's card fans its bots out behind its avatar and names them", async ({ page }) => {
    const { card } = await openHome(page, [sales, lawyer]);

    await expect(card).toContainText("2 bots · Sales, Lawyer");
    await expect(card.getByTestId("bot-fan")).toContainText("SA");
    await expect(card.getByTestId("bot-fan")).not.toContainText("+");
  });

  test("more than two bots fan out as one face and a count", async ({ page }) => {
    const { card } = await openHome(page, [sales, lawyer, bot(NEW_BOT_ID, "Researcher")]);

    await expect(card).toContainText("3 bots · Sales, Lawyer, Researcher");
    await expect(card.getByTestId("bot-fan")).toContainText("+2");
  });

  const switchToList = async (page: Page) => {
    await page.getByRole("group", { name: "View" }).getByRole("button", { name: "List", exact: true }).click();
  };
  const botsOf = (page: Page) => page.getByRole("list", { name: "Front Desk's bots" });
  const toggle = (page: Page, action: "Show" | "Hide") =>
    page.getByRole("button", { name: `${action} Front Desk's bots` });

  test("the list opens a parent to show its bots as rows, and keeps them open across a reload", async ({ page }) => {
    await openHome(page, [sales, { ...lawyer, status: "ERROR" }]);
    await switchToList(page);
    await expect(page.getByRole("link", { name: "View Front Desk" })).toContainText("2 bots · 1 needs attention");
    await expect(botsOf(page)).toHaveCount(0);

    await toggle(page, "Show").click();
    await expect(toggle(page, "Hide")).toHaveAttribute("aria-expanded", "true");
    const rows = botsOf(page).getByRole("listitem");
    await expect(rows).toHaveCount(2);
    await expect(botsOf(page).getByRole("link", { name: "View Sales" })).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/agents/${SALES_ID}`,
    );
    await expect(botsOf(page).getByRole("link", { name: "View Lawyer" })).toContainText("Needs attention");
    await expect(page).toHaveURL(new RegExp(`[?&]bots=${MOCK_AGENT_ID}`));

    await page.reload();
    await expect(botsOf(page).getByRole("listitem")).toHaveCount(2);

    await toggle(page, "Hide").click();
    await expect(botsOf(page)).toHaveCount(0);
    await expect(page).not.toHaveURL(/bots=/);
  });

  test("an opened parent's bots fit a phone-width list", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 360, height: 900 });
    await openHome(page, [sales, lawyer], parent, `?bots=${MOCK_AGENT_ID}`);
    await switchToList(page);
    await expect(botsOf(page).getByRole("listitem")).toHaveCount(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({ path: testInfo.outputPath("team-list-bots.png"), fullPage: true });
  });

  test("search and filters find a bot inside its parent, which opens on the match", async ({ page }) => {
    await openHome(page, [sales, { ...lawyer, status: "ERROR" }]);
    await page.getByRole("searchbox", { name: "Search displayed teammates" }).fill("Law");
    // The grid keeps the parent's card, as its bot matched.
    await expect(page.getByRole("link", { name: "View Front Desk" })).toBeVisible();

    await switchToList(page);
    await expect(page.getByRole("link", { name: "View Front Desk" })).toContainText("1 matching bot");
    await expect(botsOf(page).getByRole("listitem")).toHaveCount(1);
    await expect(botsOf(page).getByRole("link", { name: "View Lawyer" })).toBeVisible();
    await expect(toggle(page, "Hide")).toBeDisabled();

    await page.getByRole("searchbox", { name: "Search displayed teammates" }).fill("");
    await expect(botsOf(page)).toHaveCount(0);

    // The parent is idle; only its bot needs attention.
    await page.getByRole("combobox", { name: "Status", exact: true }).click();
    await page.getByRole("option", { name: "Needs attention", exact: true }).click();
    await expect(botsOf(page).getByRole("listitem")).toHaveCount(1);
    await expect(botsOf(page).getByRole("link", { name: "View Lawyer" })).toBeVisible();
    await page.getByRole("combobox", { name: "Status", exact: true }).click();
    await page.getByRole("option", { name: "Working", exact: true }).click();
    await expect(page.getByText("No teammates match", { exact: true })).toBeVisible();
  });

  test("reads the bots' health in the team's one request, so a running bot's row says how it is", async ({ page }) => {
    const healthRequests: URL[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname.endsWith("/agents/health")) healthRequests.push(url);
    });
    await openHome(
      page,
      [{ ...sales, status: "RUNNING" }, lawyer],
      { ...parent, status: "RUNNING" },
      `?bots=${MOCK_AGENT_ID}`,
    );
    await switchToList(page);

    await expect(botsOf(page).getByRole("link", { name: "View Sales" })).toContainText("Working");
    await expect(botsOf(page).getByRole("link", { name: "View Lawyer" })).toContainText("Idle");
    expect(healthRequests.length).toBeGreaterThan(0);
    expect(healthRequests[0].searchParams.getAll("agent_ids").sort()).toEqual([MOCK_AGENT_ID, SALES_ID].sort());
  });
});

test.describe("Sharing and trust", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  const TRUST_WARNING = "Bots in one Agent can read each other's credentials.";
  const ADA = {
    user_id: mockAssignedMember.user_id,
    email: mockAssignedMember.email,
    full_name: mockAssignedMember.full_name,
    role: "MEMBER",
    is_pending: false,
  };
  const GRACE = {
    user_id: "99999999-9999-4999-8999-999999999999",
    email: "grace@example.com",
    full_name: "Grace Hopper",
    role: "MEMBER",
    is_pending: false,
  };
  const NO_SHARES = { general_access: { role: null }, assignments: [] };

  async function openBotShare(
    page: Page,
    { parentShare = mockShareSettingsRestricted as unknown, agent = parent } = {},
  ) {
    const { data } = await setUp(page, agent);
    await data.agents.interceptGetShareRolesRequest();
    await data.agents.interceptGetAgentShareRequest({ body: parentShare });
    await data.agents.interceptGetAgentShareRequest({ agentId: SALES_ID, body: NO_SHARES });
    await data.organizations.interceptGetMembers({ members: [ADA, GRACE] });
    await goto(page, SALES_ID);
    await page.getByRole("button", { name: "Share", exact: true }).click();
    return page.getByRole("dialog");
  }

  async function searchMembers(page: Page) {
    await page.getByLabel("Search Members to grant access").fill("example");
    await expect(page.getByRole("dialog").getByText(GRACE.email)).toBeVisible();
  }

  test("the new bot dialog warns that bots share a trust boundary", async ({ page }) => {
    await setUp(page);
    await goto(page);

    await openNewBot(page);

    await expect(page.getByText(TRUST_WARNING)).toBeVisible();
  });

  test("the bot switcher warns that bots share a trust boundary", async ({ page }) => {
    await setUp(page);
    await goto(page);

    await switcher(page).click();

    await expect(page.getByRole("menu").getByText(TRUST_WARNING)).toBeVisible();
  });

  test("sharing a bot warns that bots share a trust boundary", async ({ page }) => {
    const dialog = await openBotShare(page);

    await expect(dialog.getByText(TRUST_WARNING)).toBeVisible();
  });

  test("sharing a parent shows no bot warning", async ({ page }) => {
    const { data } = await setUp(page);
    await data.agents.interceptGetShareRolesRequest();
    await data.agents.interceptGetAgentShareRequest();
    await goto(page);

    await page.getByRole("button", { name: "Share", exact: true }).click();

    await expect(page.getByRole("heading", { name: "Share Front Desk" })).toBeVisible();
    await expect(page.getByRole("dialog").getByText(TRUST_WARNING)).toHaveCount(0);
  });

  test("a bot can be shared only with members who can open its parent", async ({ page }) => {
    const dialog = await openBotShare(page);

    await searchMembers(page);

    await expect(dialog.getByRole("button", { name: `Add ${ADA.email}` })).toBeVisible();
    await expect(dialog.getByRole("button", { name: `Add ${GRACE.email}` })).toHaveCount(0);
    await expect(dialog.getByText("Needs access to Front Desk first")).toBeVisible();
  });

  test("a parent open to the whole organization lets anyone be added", async ({ page }) => {
    const dialog = await openBotShare(page, { parentShare: mockShareSettingsAll });

    await searchMembers(page);

    await expect(dialog.getByRole("button", { name: `Add ${GRACE.email}` })).toBeVisible();
  });

  test("without access management on the parent, the server decides", async ({ page }) => {
    const asked: string[] = [];
    page.on("request", (request) => {
      if (request.url().endsWith(`/agents/${MOCK_AGENT_ID}/share`)) asked.push(request.url());
    });
    const dialog = await openBotShare(page, {
      agent: { ...parent, allowed_actions: ["agent.read", "activity.read"] },
    });

    await searchMembers(page);

    await expect(dialog.getByRole("button", { name: `Add ${GRACE.email}` })).toBeVisible();
    expect(asked).toEqual([]);
  });

  test("general access on a bot needs general access on its parent", async ({ page }) => {
    const dialog = await openBotShare(page);

    await expect(dialog.getByRole("option", { name: "All Organization Members" })).toBeDisabled();
    await expect(dialog.getByText("Give Front Desk General access first.")).toBeVisible();
  });

  test("a parent with general access lets its bot have it too", async ({ page }) => {
    const dialog = await openBotShare(page, { parentShare: mockShareSettingsAll });

    await expect(dialog.getByRole("option", { name: "All Organization Members" })).toBeEnabled();
    await expect(dialog.getByText("Give Front Desk General access first.")).toHaveCount(0);
  });
});
