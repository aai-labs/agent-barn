import { expect, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";
import { DashboardPage } from "../pages/dashboard-page.po";
import {
  agentListForFilters,
  agentListWithMetadata,
  agentListWithoutMetadata,
  agentListWithPollingStates,
} from "../fixtures/agent-list";
import { MOCK_AGENT_ID, mockAgent } from "../pages/data-support/agent-data-support.po";
import { TEST_ORG_ID } from "../constants";
import userContext from "../fixtures/user-context.json";

test.describe("Dashboard Page", () => {
  let dashboardPage: DashboardPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    dashboardPage = new DashboardPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.organizations.interceptGetOrganizationLlmBudget();
    await dataSupportPage.agents.interceptGetAgentsRequest();
    await dataSupportPage.agents.interceptGetAgentHealthRequest();
  });

  for (const endedTrial of [false, true]) {
    test(`a ${endedTrial ? "former trial" : "non-trial"} organization opens custom hiring directly`, async ({
      page,
    }) => {
      await dataSupportPage.users.interceptGetUserContextRequest({
        userContext: {
          ...userContext,
          ...(endedTrial
            ? {
                signed_up_at: "2026-10-01T12:00:00Z",
                onboarding_completed_at: "2026-10-01T12:05:00Z",
                trial_ended_at: "2026-10-14T12:00:00Z",
              }
            : {}),
          organization_users: userContext.organization_users.map((membership) => ({
            ...membership,
            organization: { ...membership.organization, is_trial: false },
          })),
        },
      });
      await dataSupportPage.agents.interceptGetTemplatesRequest();
      await dataSupportPage.agents.interceptGetModelsRequest();
      await dataSupportPage.agents.interceptNameSuggestionRequest();
      const requests = dataSupportPage.agents.trackHiringRequests();
      await dashboardPage.goto();
      // Both ways to hire on the team page: the "Your team" header's button and the card.
      for (const header of [false, true]) {
        await (
          header
            ? page.getByRole("main").getByRole("button", { name: "Hire agent", exact: true })
            : dashboardPage.hireCard()
        ).click();
        await expect(page.getByRole("heading", { name: "Build your own agent", exact: true })).toBeVisible();
        await expect(page.getByRole("heading", { name: "How would you like to start?" })).toHaveCount(0);
        await expect(page.getByRole("radio", { name: /Ready-made assistant/ })).toHaveCount(0);
        await dashboardPage.closeHireDialog();
      }
      expect(requests.creations).toHaveLength(0);
    });
  }

  test("should load dashboard with agent cards", async ({ page }) => {
    await dashboardPage.goto();

    await expect(dashboardPage.heading()).toBeVisible();
    await expect(page.getByText("Maya")).toBeVisible();
  });

  test("an agent stopped for unusual activity says so on its card", async ({ page }) => {
    const quarantined = { ...mockAgent, status: "STOPPED", quarantined_at: "2026-11-27T09:00:00Z" };
    await dataSupportPage.agents.interceptGetAgentsRequest({
      body: { page: 1, page_size: 50, total: 1, items: [quarantined] },
    });

    await dashboardPage.goto();

    await expect(page.getByRole("heading", { name: mockAgent.name })).toBeVisible();
    await expect(page.getByText("Stopped for unusual activity", { exact: true })).toBeVisible();
  });

  test("shows running and idle counts", async ({ page }) => {
    await dashboardPage.goto();

    await expect(page.getByText(/working now/)).toBeVisible();
  });

  test("reads the team's health in one request every 30 seconds, skipping restricted or stopped cards", async ({
    page,
  }) => {
    await page.clock.install();
    await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListWithPollingStates });
    const perCard = await Promise.all(
      agentListWithPollingStates.items.map((agent) =>
        dataSupportPage.agents.interceptGetAgentHealthRequest({ agentId: agent.id }),
      ),
    );
    const batches = dataSupportPage.agents.batchHealthRequests;
    const [permitted] = agentListWithPollingStates.items;
    await dashboardPage.goto();
    await expect.poll(() => batches.length).toBe(1);
    expect(batches[0]).toEqual([permitted.id]);
    await expect(dashboardPage.agentCard("Read-only metadata")).toBeVisible();
    await expect(dashboardPage.agentCard("Read-only metadata").getByText("Running", { exact: true })).toBeVisible();
    await page.clock.runFor(29_000);
    expect(batches).toHaveLength(1);
    await page.clock.runFor(1_000);
    await expect.poll(() => batches.length).toBe(2);
    expect(batches[1]).toEqual([permitted.id]);
    // No card asks for its own health any more.
    expect(perCard.map((request) => request.count)).toEqual([0, 0, 0]);
  });

  test("an unreachable pod reads Disconnected, and opening the Agent shows no raw reason", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentHealthRequest({
      status: 503,
      body: { detail: { status: "error", reason: "unreachable" } },
    });
    await dataSupportPage.agents.interceptGetAgentRequest();
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
    await dashboardPage.goto();
    await expect(dashboardPage.agentCard("Maya").getByText("Disconnected", { exact: true })).toBeVisible();

    // Client-side, so the Agent page starts from the Team page's cached health.
    await dashboardPage.agentCard("Maya").click();
    await page.waitForURL(new RegExp(`/agents/${MOCK_AGENT_ID}`));
    await expect(page.getByRole("heading", { name: "Maya" }).first()).toBeVisible();
    await expect(page.getByTestId("agent-health-banner")).toHaveCount(0);
  });

  test("a failed health read shows the team as Disconnected, not their last health", async ({ page }) => {
    await page.route("**/api/v1/organizations/*/agents/health?*", (route) =>
      route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "boom" }) }),
    );
    await dashboardPage.goto();

    await expect(dashboardPage.agentCard("Maya").getByText("Disconnected", { exact: true })).toBeVisible();
  });

  test("shows creator and reveals the exact last-activity time on hover", async ({ page }) => {
    await dashboardPage.goto();
    const card = dashboardPage.agentCard("Maya");
    const time = dashboardPage.lastActivityTime("Maya");
    await expect(card.getByText("By Tommy", { exact: true })).toBeVisible();
    await expect(time).toHaveAttribute("datetime", mockAgent.last_activity_at);
    await expect(time).toHaveCSS("opacity", "0");
    await card.hover();
    await expect(time).toHaveCSS("opacity", "1");
    await expect(card.getByRole("button")).toHaveCount(0);
    await expect(card).toHaveAccessibleDescription(/Working By Tommy .*Last active/);
    await expect(page.getByText(/1 quiet for 2\+ weeks/)).toBeVisible();
  });

  test("badges both idle and working teammates", async () => {
    await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListWithPollingStates });
    await dashboardPage.goto();
    const idleCard = dashboardPage.agentCard(agentListWithPollingStates.items[1].name);
    await expect(idleCard.getByText("Idle", { exact: true })).toHaveCount(1);
    await expect(idleCard.getByText("Last active")).toHaveCount(0);
    await expect(dashboardPage.agentCard("Maya").getByText("Last active")).toBeVisible();
    await expect(dashboardPage.agentCard("Maya").getByText("Working", { exact: true })).toBeVisible();
  });

  test("does not mistake an older API's missing metadata for an empty history", async () => {
    await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListWithoutMetadata });
    await dashboardPage.goto();
    await expect(dashboardPage.agentCard("Maya").getByText("Creator not recorded", { exact: true })).toBeVisible();
    await expect(dashboardPage.agentCard("Maya").getByText("Not available", { exact: true })).toBeVisible();
  });

  for (const keyboard of [false, true]) {
    test(`hire card opens the hiring dialog with ${keyboard ? "Enter" : "a click"}`, async () => {
      await dataSupportPage.agents.interceptGetTemplatesRequest();
      await dataSupportPage.agents.interceptGetModelsRequest();
      await dataSupportPage.agents.interceptNameSuggestionRequest();
      await dashboardPage.goto();
      await expect(dashboardPage.hireCard()).toHaveCount(1);
      await dashboardPage.openHireCard(keyboard);
      await expect(dashboardPage.agentNameInput()).toBeVisible();
      await dashboardPage.closeHireDialog();
      await expect(dashboardPage.hireCard()).toBeVisible();
    });

    test(`whole-card navigation works with ${keyboard ? "Enter" : "a click"}`, async ({ page }) => {
      await dataSupportPage.agents.interceptGetAgentRequest();
      await dataSupportPage.agents.interceptGetAgentTemplateRequest();
      await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
      await dashboardPage.goto();
      await dashboardPage.openAgent("Maya", keyboard);
      await expect(page).toHaveURL(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}`);
    });
  }

  for (const width of [360, 1100]) {
    test(`footers stay at the bottom with wrapping content at ${width}px`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 });
      await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListWithMetadata });
      await dashboardPage.goto();
      const legacy = dashboardPage.agentCard("Karl the Assistant with a longer name");
      await expect(legacy.getByText("Creator not recorded", { exact: true })).toBeVisible();
      await expect(legacy.getByText("No activity yet", { exact: true })).toBeVisible();
      const restricted = dashboardPage.agentCard("Read-only metadata");
      await expect(restricted.getByText("Not available", { exact: true })).toBeVisible();
      await expect(restricted.getByText("By tommy@example.com", { exact: true })).toBeVisible();
      for (const name of agentListWithMetadata.items.map((agent) => agent.name)) {
        expect(await dashboardPage.cardFooterBottomGap(name)).toBeLessThanOrEqual(1);
      }
      await page.screenshot({ path: testInfo.outputPath("team-cards.png"), fullPage: true });
    });
  }

  test("search filters displayed teammates and offers a clear empty state", async () => {
    await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListWithMetadata });
    await dashboardPage.goto();
    await dashboardPage.searchTeammates("Karl");
    await expect(dashboardPage.agentCard("Maya")).toHaveCount(0);
    await expect(dashboardPage.agentCard("Karl the Assistant with a longer name")).toBeVisible();
    await dashboardPage.searchTeammates("no-such-agent");
    await expect(dashboardPage.agentCard("Karl the Assistant with a longer name")).toHaveCount(0);
    await expect(dashboardPage.hireCard()).toBeVisible();
    await dashboardPage.searchTeammates("");
    await expect(dashboardPage.agentCard("Maya")).toBeVisible();
  });

  test("starts in the grid and remembers the list across a reload", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListForFilters });
    await dashboardPage.goto();
    await expect(dashboardPage.viewButton("Grid")).toHaveAttribute("aria-pressed", "true");
    await expect(dashboardPage.hireCard()).toBeVisible();

    await dashboardPage.switchView("List");
    const list = dashboardPage.teammateList();
    await expect(list.getByRole("listitem")).toHaveCount(3);
    await expect(dashboardPage.hireCard()).toHaveCount(0);
    const maya = dashboardPage.agentCard("Maya");
    await expect(maya.getByText("Working", { exact: true })).toBeVisible();
    await expect(maya.getByText("gpt-5-mini")).toBeVisible();
    await expect(dashboardPage.agentCard("Ada").getByText("Idle", { exact: true })).toBeVisible();
    await expect(dashboardPage.agentCard("Read-only metadata").getByText("Not available")).toBeVisible();

    // This browser remembers the choice, not the URL.
    await expect(page).not.toHaveURL(/view=/);
    await page.reload();
    await expect(dashboardPage.viewButton("List")).toHaveAttribute("aria-pressed", "true");
    await expect(dashboardPage.teammateList().getByRole("listitem")).toHaveCount(3);

    await dashboardPage.switchView("Grid");
    await page.reload();
    await expect(dashboardPage.viewButton("Grid")).toHaveAttribute("aria-pressed", "true");
    await expect(dashboardPage.hireCard()).toBeVisible();
  });

  test("a reload in list view waits in the list's shape, not the grid's", async ({ page }) => {
    const hydrationErrors: string[] = [];
    page.on("console", (message) => {
      if (message.type() === "error" && /hydrat/i.test(message.text())) hydrationErrors.push(message.text());
    });
    await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListForFilters });
    await dashboardPage.goto();
    await dashboardPage.switchView("List");
    await expect(dashboardPage.teammateList().getByRole("listitem")).toHaveCount(3);

    let release!: () => void;
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route("**/api/v1/organizations/*/agents/summaries?*", async (route) => {
      await held;
      await route.fallback();
    });
    await page.reload();
    await expect(dashboardPage.listSkeleton()).toBeVisible();
    await expect(dashboardPage.hireCard()).toHaveCount(0);
    release();
    await expect(dashboardPage.teammateList().getByRole("listitem")).toHaveCount(3);
    await expect(dashboardPage.listSkeleton()).toHaveCount(0);
    expect(hydrationErrors).toEqual([]);
  });

  test("filters by status, model and channel together with the search, in either view", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListForFilters });
    await dashboardPage.goto();
    const teammates = page.getByRole("main").getByRole("link", { name: /^View / });
    await expect(teammates).toHaveCount(3);

    // In the grid.
    await dashboardPage.chooseFilter("Status", "Working");
    await expect(teammates).toHaveCount(1);
    await expect(dashboardPage.agentCard("Maya")).toBeVisible();
    await expect(page).toHaveURL(/[?&]status=working/);
    await dashboardPage.chooseFilter("Status", "Quiet for 2+ weeks");
    await expect(teammates).toHaveCount(1);
    await expect(dashboardPage.agentCard("Maya")).toBeVisible();
    await dashboardPage.chooseFilter("Status", "Running");
    await expect(teammates).toHaveCount(1);
    await expect(dashboardPage.agentCard("Read-only metadata")).toBeVisible();

    // The filter carries over to the list.
    await dashboardPage.switchView("List");
    const rows = dashboardPage.teammateList().getByRole("listitem");
    await expect(rows).toHaveCount(1);
    await expect(dashboardPage.agentCard("Read-only metadata")).toBeVisible();
    await dashboardPage.chooseFilter("Status", "All statuses");
    await expect(rows).toHaveCount(3);

    await dashboardPage.chooseFilter("Model", "anthropic/claude-sonnet");
    await expect(rows).toHaveCount(1);
    await expect(dashboardPage.agentCard("Ada")).toBeVisible();
    await dashboardPage.chooseFilter("Model", "All models");

    await dashboardPage.chooseFilter("Channel", "Slack");
    await expect(rows).toHaveCount(2);
    await expect(dashboardPage.agentCard("Ada")).toHaveCount(0);
    await dashboardPage.searchTeammates("read");
    await expect(rows).toHaveCount(1);
    await expect(dashboardPage.agentCard("Read-only metadata")).toBeVisible();

    await dashboardPage.searchTeammates("");
    await dashboardPage.chooseFilter("Status", "Idle");
    await expect(page.getByText("No teammates match", { exact: true })).toBeVisible();
    await expect(page.getByText("Try another name, or clear your search or filters.", { exact: true })).toBeVisible();
    await dashboardPage.clearFilters();
    await expect(rows).toHaveCount(3);
    await expect(page).not.toHaveURL(/status=|model=|channel=/);
  });

  for (const width of [360, 1280]) {
    test(`list view fits a ${width}px window`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 });
      await dataSupportPage.agents.interceptGetAgentsRequest({ body: agentListForFilters });
      await dashboardPage.goto();
      await dashboardPage.switchView("List");
      await expect(dashboardPage.teammateList().getByRole("listitem")).toHaveCount(3);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      await page.screenshot({ path: testInfo.outputPath("team-list.png"), fullPage: true });
    });
  }

  test("reads every page of the team, so search finds a teammate past the first page", async ({ page }) => {
    const team = Array.from({ length: 130 }, (_, index) => ({
      ...mockAgent,
      id: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
      name: `Teammate ${index + 1}`,
    }));
    const requestedPages = await dataSupportPage.agents.interceptGetAgentsPagesRequest(team);
    await dashboardPage.goto();

    await expect(page.getByText("130 working now · 0 idle")).toBeVisible();
    await expect(page.getByText(/Showing \d+ of/)).toHaveCount(0);
    await dashboardPage.searchTeammates("Teammate 130");
    await expect(dashboardPage.agentCard("Teammate 130")).toBeVisible();
    await expect(page.getByRole("main").getByRole("link", { name: /^View / })).toHaveCount(1);
    expect(requestedPages).toEqual([1, 2]);
  });

  for (const width of [320, 768, 1024, 1440]) {
    test(`empty non-trial team offers custom hiring at ${width}px`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 });
      await dataSupportPage.agents.interceptGetAgentsRequest({
        body: { page: 1, page_size: 50, total: 0, items: [] },
      });
      await dataSupportPage.agents.interceptGetTemplatesRequest();
      await dataSupportPage.agents.interceptGetModelsRequest();
      await dataSupportPage.agents.interceptNameSuggestionRequest();
      await dashboardPage.goto();

      await expect(page.getByRole("heading", { name: "Meet your first AI teammate." })).toBeVisible();
      await expect(dashboardPage.hireCard()).toHaveCount(1);
      await expect(page.getByRole("button", { name: "Try a ready-made assistant" })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Hire agent", exact: true })).toHaveCount(0);
      await expect(page.getByText("0 working now · 0 idle")).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      await page.screenshot({ path: testInfo.outputPath("empty-team.png"), fullPage: true });
      await dashboardPage.openHireChoices(true);
      await expect(page.getByRole("heading", { name: "Build your own agent", exact: true })).toBeVisible();
      await expect(page.getByRole("heading", { name: "How would you like to start?" })).toHaveCount(0);
      await expect(dashboardPage.agentNameInput()).toBeVisible();
      await dashboardPage.closeHireDialog();
    });
  }

  test("shows error state when agents fail to load", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentsRequest({
      status: 500,
      detail: "Agents service unavailable",
    });

    await dashboardPage.goto();

    await expect(page.getByText("We couldn't load your agents")).toBeVisible();
    await expect(page.getByText("Agents service unavailable")).toBeVisible();
  });

  test("shows the server as unreachable when user context answers 500", async ({ page }) => {
    await dataSupportPage.users.interceptGetUserContextRequest({
      status: 500,
      detail: "Account service unavailable",
    });

    await dashboardPage.goto();

    await expect(page.getByText("Can't reach Agent Barn")).toBeVisible();
    await expect(page.getByText("Account service unavailable")).toBeVisible();
  });

  test("shows an inline error state when a later users search fails", async ({ page }) => {
    await dataSupportPage.users.interceptGetUsersRequest({
      status: 500,
      detail: "Users service unavailable",
      failAfterRequests: 1,
    });

    await dashboardPage.gotoUsers();
    await dashboardPage.searchInput("Search users").fill("ada");

    await expect(page.getByText("We couldn't load users")).toBeVisible();
    await expect(page.getByText("Users service unavailable")).toBeVisible();
  });

  test("shows an inline error state when a later organizations search fails", async ({ page }) => {
    await dataSupportPage.users.interceptGetOrganizationsRequest({
      status: 500,
      detail: "Organizations service unavailable",
      failAfterRequests: 1,
    });

    await dashboardPage.gotoOrganizations();
    await dashboardPage.searchInput("Search organizations").fill("aai");

    await expect(page.getByText("We couldn't load organizations")).toBeVisible();
    await expect(page.getByText("Organizations service unavailable")).toBeVisible();
  });
});
