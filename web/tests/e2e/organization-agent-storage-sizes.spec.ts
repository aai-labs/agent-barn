import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { AgentConfigurationPage } from "../pages/agent-configuration-page.po";
import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { AgentStorageSizeDataSupport, mockStorageSize } from "../pages/data-support/agent-storage-size-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { ORG_A_ID } from "../pages/data-support/organization-data-support.po";
import { DashboardPage } from "../pages/dashboard-page.po";

const GIB = 1024 ** 3;
const STANDARD = mockStorageSize();
const MEDIUM = mockStorageSize({
  id: "33333333-3333-4333-8333-00000000000a",
  name: "Medium",
  storage_bytes: 5 * GIB,
  is_default: false,
  sort_order: 5,
});
const LARGE = mockStorageSize({
  id: "33333333-3333-4333-8333-00000000000b",
  name: "Large",
  storage_bytes: 20 * GIB,
  is_default: false,
  sort_order: 20,
});

const option = ({ id, name, storage_bytes, is_default }: typeof STANDARD) => ({ id, name, storage_bytes, is_default });

/** An Agent on Large whose owner may change its storage: Medium and Standard are less than it has. */
function movableAgent() {
  return {
    ...mockAgent,
    agent_storage_size_id: LARGE.id,
    agent_storage_size: option(LARGE),
    provisioned_storage_bytes: 20 * GIB,
    allowed_actions: [...mockAgentAllowedActions, "agent.size.manage"],
  };
}

function interruptedMove() {
  return {
    in_progress: false,
    interrupted: true,
    step: "RESTORING",
    outcome: null,
    target_storage_size: option(MEDIUM),
    restore_point_id: "55555555-5555-4555-8555-000000000001",
    failure_reason: null,
  };
}

async function signIn(page: Page) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  return data;
}

/** The Agent's Overview, where its notices are. */
async function openOverview(page: Page, agent: Record<string, unknown>) {
  const data = await signIn(page);
  await data.agents.interceptGetAgentRequest({ body: agent });
  await data.agents.interceptGetAgentTemplateRequest();
  await data.agents.interceptGetAgentHealthRequest();
  await data.agents.interceptGetConversationChannelsRequest();
  await data.agents.interceptGetTemplatesRequest();
  await data.agents.interceptGetAgentConfigurationRequest();
  await data.agents.interceptGetModelsRequest();
  await new AgentDetailPage(page).goto(MOCK_AGENT_ID);
}

async function openAgent(page: Page, agent: Record<string, unknown>) {
  const data = await signIn(page);
  await data.agents.interceptGetAgentRequest({ body: agent });
  await data.agents.interceptGetAgentConfigurationRequest();
  await data.agents.interceptGetTemplatesRequest();
  await data.agents.interceptGetTemplateVersionsRequest();
}

test.describe("Organizations choosing Agent storage", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("a Platform Administrator lets an organization choose storage sizes", async ({ page }) => {
    const data = await signIn(page);
    const storage = new AgentStorageSizeDataSupport(page);
    await storage.intercept({ sizes: [STANDARD, MEDIUM, { ...LARGE, agent_count: 2 }] });
    const organization = {
      id: ORG_A_ID,
      created_at: "2024-01-01T00:00:00Z",
      updated_at: "2024-01-01T00:00:00Z",
      name: "AAI Labs",
      description: "Starter organization",
      owner_email: "owner@example.com",
      owner_name: "Grace Hopper",
      llm_budget_usd: 100,
      llm_budget_duration: "30d",
      llm_own_budget_usd: null,
      is_trial: false,
      agent_size_ids: [],
      agent_storage_size_ids: [],
    };
    await data.organizations.interceptGetPlatformOrganization({ organization });
    const { writes } = await storage.interceptSetOrganizationStorageSizes(organization);

    await page.goto(`/dashboard/platform/organizations/${ORG_A_ID}`);
    const card = page.getByRole("region", { name: "Agent storage" });
    const toggle = card.getByRole("switch", { name: "Can choose storage" });
    await expect(card).toContainText("Every agent gets Standard, the default");

    await toggle.click();
    await card.getByRole("checkbox", { name: "Large" }).click();
    await card.getByRole("button", { name: "Save" }).click();

    await expect(card.getByRole("button", { name: "Save" })).toHaveCount(0);
    expect(writes).toEqual([{ agent_storage_size_ids: [LARGE.id] }]);

    await toggle.click();
    await expect(card.getByTestId("agent-storage-sizes-withdraw-note")).toContainText("2 agents on Large stay on it");
  });

  test("an owner hires an agent with more storage, with the default preselected", async ({ page }) => {
    const data = await signIn(page);
    await data.agents.interceptGetAgentsRequest();
    await data.agents.interceptGetAgentHealthRequest();
    await data.agents.interceptGetTemplatesRequest();
    await data.agents.interceptGetModelsRequest();
    await data.agents.interceptNameSuggestionRequest();
    await data.agents.interceptCreateAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
    await data.agents.interceptStartAgentRequest();
    await new AgentStorageSizeDataSupport(page).interceptOrganizationStorageSizes({ allowed: [LARGE] });

    const dashboard = new DashboardPage(page);
    await dashboard.goto();
    await dashboard.openHireCard();
    await page.getByRole("combobox", { name: "Template", exact: true }).click();
    await page.getByRole("option", { name: "General Purpose · v1" }).click();

    const storage = page.getByRole("combobox", { name: "Storage" });
    await expect(storage).toHaveText("Standard · 1 GiB (default)");
    await storage.click();
    await page.getByRole("option", { name: "Large · 20 GiB" }).click();

    const create = page.waitForRequest((request) => request.url().endsWith("/agents") && request.method() === "POST");
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();
    expect((await create).postDataJSON()).toEqual(expect.objectContaining({ agent_storage_size_id: LARGE.id }));
  });

  test("an owner gives an agent more storage at once", async ({ page }) => {
    const agent = {
      ...mockAgent,
      agent_storage_size_id: MEDIUM.id,
      agent_storage_size: option(MEDIUM),
      provisioned_storage_bytes: 5 * GIB,
      allowed_actions: [...mockAgentAllowedActions, "agent.size.manage"],
    };
    await openAgent(page, agent);
    const storage = new AgentStorageSizeDataSupport(page);
    await storage.interceptOrganizationStorageSizes({ allowed: [MEDIUM, LARGE] });
    const { writes } = await storage.interceptSetAgentStorageSize(agent, [STANDARD, MEDIUM, LARGE]);

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);
    const picker = page.getByTestId("agent-storage-tile").getByRole("combobox", { name: "Storage" });
    await expect(picker).toHaveText("Medium · 5 GiB");

    await picker.click();
    await page.getByRole("option", { name: "Large · 20 GiB" }).click();

    await expect(picker).toHaveText("Large · 20 GiB");
    expect(writes).toEqual([{ agent_storage_size_id: LARGE.id }]);
  });

  test("a member who can't manage sizes sees an agent's storage but can't change it", async ({ page }) => {
    await openAgent(page, {
      ...mockAgent,
      agent_storage_size_id: MEDIUM.id,
      agent_storage_size: option(MEDIUM),
      allowed_actions: mockAgentAllowedActions.filter((action) => action !== "agent.size.manage"),
    });
    await new AgentStorageSizeDataSupport(page).interceptOrganizationStorageSizes({ allowed: [MEDIUM, LARGE] });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);
    const tile = page.getByTestId("agent-storage-tile");

    await expect(tile).toContainText("Medium · 5 GiB");
    await expect(tile.getByRole("combobox")).toHaveCount(0);
  });

  test("an owner gives an agent less storage once they confirm that its files move", async ({ page }) => {
    const agent = movableAgent();
    await openAgent(page, agent);
    const storage = new AgentStorageSizeDataSupport(page);
    await storage.interceptOrganizationStorageSizes({ allowed: [MEDIUM, LARGE] });
    const { writes } = await storage.interceptSetAgentStorageSize(agent, [STANDARD, MEDIUM, LARGE], {
      contentBytes: 300 * 1024 ** 2,
    });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);
    const tile = page.getByTestId("agent-storage-tile");
    await tile.getByRole("combobox", { name: "Storage" }).click();
    await page.getByRole("option", { name: "Medium · 5 GiB" }).click();

    const confirm = page.getByRole("dialog", { name: "Move Maya to Medium?" });
    await expect(confirm).toContainText("Medium (5 GiB) is less than the 20 GiB Maya has");
    await expect(confirm).toContainText("Maya is stopped while they move and starts again once they have.");
    await expect(confirm.getByTestId("storage-move-content")).toHaveText(
      "Its files took 300 MiB when last measured, 2 days ago.",
    );
    await expect(confirm.getByTestId("storage-move-tight")).toHaveCount(0);
    // Asking for a smaller size is how the confirmation starts, not an error.
    await expect(confirm.getByRole("alert")).toHaveCount(0);
    await confirm.getByRole("button", { name: "Move files" }).click();

    await expect(confirm).toBeHidden();
    expect(writes).toEqual([
      { agent_storage_size_id: MEDIUM.id },
      { agent_storage_size_id: MEDIUM.id, move_data: true },
    ]);
    await expect(tile.getByTestId("agent-storage-moving")).toHaveText("Moving to Medium…");
    await expect(tile.getByRole("combobox", { name: "Storage" })).toBeDisabled();
    await expect(page.getByTestId("agent-storage-move-notice")).toContainText("Maya's files are moving to Medium.");
  });

  test("cancelling a move to less storage sends nothing more and keeps the size", async ({ page }) => {
    const agent = movableAgent();
    await openAgent(page, agent);
    const storage = new AgentStorageSizeDataSupport(page);
    await storage.interceptOrganizationStorageSizes({ allowed: [MEDIUM, LARGE] });
    const { writes } = await storage.interceptSetAgentStorageSize(agent, [STANDARD, MEDIUM, LARGE]);

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);
    const picker = page.getByTestId("agent-storage-tile").getByRole("combobox", { name: "Storage" });
    await picker.click();
    await page.getByRole("option", { name: "Medium · 5 GiB" }).click();
    const confirm = page.getByRole("dialog", { name: "Move Maya to Medium?" });
    await expect(confirm.getByTestId("storage-move-content")).toHaveText(
      "How much space its files take is measured before anything changes.",
    );
    await confirm.getByRole("button", { name: "Cancel" }).click();

    await expect(confirm).toBeHidden();
    expect(writes).toEqual([{ agent_storage_size_id: MEDIUM.id }]);
    await expect(picker).toHaveText("Large · 20 GiB");
    await expect(picker).toBeEnabled();
  });

  test("the confirmation warns when the files would leave the smaller size too little room", async ({ page }) => {
    const agent = movableAgent();
    await openAgent(page, agent);
    const storage = new AgentStorageSizeDataSupport(page);
    await storage.interceptOrganizationStorageSizes({ allowed: [MEDIUM, LARGE] });
    // Under 90% of Medium's 5 GiB, but over the most the API lets a move to it hold.
    await storage.interceptSetAgentStorageSize(agent, [STANDARD, MEDIUM, LARGE], { contentBytes: 4.3 * GIB });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await page.getByTestId("agent-storage-tile").getByRole("combobox", { name: "Storage" }).click();
    await page.getByRole("option", { name: "Medium · 5 GiB" }).click();

    const confirm = page.getByRole("dialog", { name: "Move Maya to Medium?" });
    await expect(confirm.getByTestId("storage-move-content")).toHaveText(
      "Its files took 4.3 GiB when last measured, 2 days ago.",
    );
    await expect(confirm.getByTestId("storage-move-tight")).toContainText("too little room to keep working");
  });

  test("an owner finishes an interrupted move from the agent's page", async ({ page }) => {
    const agent = {
      ...movableAgent(),
      status: "STOPPED",
      storage_move: interruptedMove(),
    };
    await openAgent(page, agent);
    const storage = new AgentStorageSizeDataSupport(page);
    await storage.interceptOrganizationStorageSizes({ allowed: [MEDIUM, LARGE] });
    const { finishes } = await storage.interceptFinishStorageMove(agent);

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);
    const notice = page.getByTestId("agent-storage-move-notice");
    await expect(notice).toContainText("Moving Maya's files to Medium was interrupted.");
    await expect(page.getByTestId("agent-storage-moving")).toHaveText("Moving to Medium was interrupted.");
    await expect(page.getByTestId("agent-storage-tile").getByRole("combobox", { name: "Storage" })).toBeDisabled();

    await notice.getByRole("button", { name: "Finish moving" }).click();

    expect(finishes).toEqual(["POST"]);
    await expect(notice).toContainText("Maya's files are moving to Medium.");
  });

  test("while its files move, nothing on the agent's page can start it", async ({ page }) => {
    await openAgent(page, {
      ...movableAgent(),
      status: "STOPPED",
      storage_move: { ...interruptedMove(), in_progress: true, interrupted: false },
    });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-move-notice")).toBeVisible();
    await expect(new AgentDetailPage(page).lifecycleMenu().getByRole("button", { name: "Start" })).toBeDisabled();
  });

  test("someone who can't change storage is told who can finish an interrupted move", async ({ page }) => {
    await openAgent(page, { ...mockAgent, status: "STOPPED", storage_move: interruptedMove() });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    const notice = page.getByTestId("agent-storage-move-notice");
    await expect(notice).toContainText("Ask an owner or admin to finish it.");
    await expect(notice.getByRole("button", { name: "Finish moving" })).toHaveCount(0);
  });

  test("the storage says why the last move to a smaller size didn't happen", async ({ page }) => {
    await openAgent(page, {
      ...movableAgent(),
      storage_move: {
        in_progress: false,
        interrupted: false,
        step: null,
        outcome: "TOO_LARGE",
        target_storage_size: null,
        restore_point_id: null,
        failure_reason: "The Agent's files take 4.8 GiB, too much for Medium (5 GiB) to leave room to keep working.",
      },
    });
    await new AgentStorageSizeDataSupport(page).interceptOrganizationStorageSizes({ allowed: [MEDIUM, LARGE] });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-move-outcome")).toHaveText(
      "The last move to a smaller size didn't happen. The Agent's files take 4.8 GiB, too much for Medium (5 GiB) to leave room to keep working.",
    );
    await expect(page.getByTestId("agent-storage-move-notice")).toHaveCount(0);
  });

  test("the storage says when the last move didn't happen because the agent couldn't be stopped", async ({ page }) => {
    await openAgent(page, {
      ...movableAgent(),
      storage_move: {
        in_progress: false,
        interrupted: false,
        step: null,
        outcome: "NOT_STOPPED",
        target_storage_size: null,
        restore_point_id: null,
        failure_reason: "The Agent could not be stopped to move its files.",
      },
    });
    await new AgentStorageSizeDataSupport(page).interceptOrganizationStorageSizes({ allowed: [MEDIUM, LARGE] });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-move-outcome")).toHaveText(
      "The last move to a smaller size didn't happen: the agent couldn't be stopped to move its files. Try again.",
    );
  });

  test("an agent whose files moved but that didn't start again says so", async ({ page }) => {
    await openAgent(page, {
      ...mockAgent,
      status: "STOPPED",
      storage_move: {
        in_progress: false,
        interrupted: false,
        step: null,
        outcome: "SUCCEEDED",
        target_storage_size: null,
        restore_point_id: "55555555-5555-4555-8555-000000000001",
        failure_reason: "The Agent did not start again on its new storage. Its backup is kept.",
      },
    });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-move-notice")).toContainText(
      "Maya's files moved to its new storage, but it didn't start again.",
    );
  });

  test("an agent whose storage could not grow says how much it really has", async ({ page }) => {
    await openAgent(page, {
      ...mockAgent,
      agent_storage_size_id: LARGE.id,
      agent_storage_size: option(LARGE),
      provisioned_storage_bytes: 1 * GIB,
    });
    await new AgentStorageSizeDataSupport(page).interceptOrganizationStorageSizes({ allowed: [LARGE] });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-has-note")).toHaveText(
      "Has 1 GiB now. It gets 20 GiB at its next start if its storage can grow.",
    );
  });

  test("an agent's storage says it isn't a hard limit where the storage doesn't enforce it", async ({ page }) => {
    await openAgent(page, { ...mockAgent, agent_storage_size_id: null, agent_storage_size: option(STANDARD) });
    await new AgentStorageSizeDataSupport(page).interceptOrganizationStorageSizes({ sizesEnforced: false });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-not-enforced")).toHaveText(
      "Not a hard limit on this platform: it can store more.",
    );
  });

  test("an owner sees storage the platform set as locked, with no picker", async ({ page }) => {
    await openAgent(page, {
      ...mockAgent,
      agent_storage_size_id: LARGE.id,
      agent_storage_size: option(LARGE),
      agent_storage_size_set_by_platform: true,
      allowed_actions: [...mockAgentAllowedActions, "agent.size.manage"],
    });
    await new AgentStorageSizeDataSupport(page).interceptOrganizationStorageSizes({ allowed: [LARGE] });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);
    const tile = page.getByTestId("agent-storage-tile");

    await expect(tile).toContainText("Large · 20 GiB");
    await expect(tile.getByTestId("agent-storage-set-by-platform")).toHaveText("Set by platform");
    await expect(tile.getByRole("combobox")).toHaveCount(0);
  });

  test("an agent's storage says how much of it is used", async ({ page }) => {
    await openAgent(page, {
      ...mockAgent,
      status: "RUNNING",
      agent_storage_size_id: null,
      agent_storage_size: option(STANDARD),
      volume_used_bytes: 300 * 1024 ** 2,
      volume_available_bytes: GIB - 300 * 1024 ** 2,
      volume_measured_at: "2026-12-10T09:00:00Z",
    });
    await new AgentStorageSizeDataSupport(page).interceptOrganizationStorageSizes({ allowed: [STANDARD] });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-usage")).toHaveText("300 MiB of 1 GiB used");
    await expect(page.getByTestId("agent-storage-full-notice")).toHaveCount(0);
  });

  test("a stopped agent's storage says its usage is from when it last ran", async ({ page }) => {
    await openAgent(page, {
      ...mockAgent,
      status: "STOPPED",
      volume_used_bytes: 2 * GIB,
      volume_available_bytes: 18 * GIB,
      volume_measured_at: "2026-12-06T09:30:00Z",
    });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-usage")).toHaveText("2 GiB of 20 GiB used when it last ran");
  });

  test("an agent whose storage can't be measured right now says so", async ({ page }) => {
    await openAgent(page, { ...mockAgent, status: "RUNNING", volume_not_measured: "no_reading" });

    await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(page.getByTestId("agent-storage-usage")).toHaveText("Usage not measured right now");
  });

  test("an owner is told an agent is running low on storage and where to give it more", async ({ page }) => {
    await openOverview(page, {
      ...movableAgent(),
      status: "RUNNING",
      volume_used_bytes: 16 * GIB,
      volume_available_bytes: 4 * GIB,
      volume_measured_at: "2026-12-10T09:00:00Z",
    });

    const notice = page.getByTestId("agent-storage-full-notice");
    await expect(notice).toHaveAttribute("data-level", "warning");
    await expect(notice).toContainText(
      "Maya has used 80% of its storage (16 GiB of 20 GiB). Once it's full, Maya can't save anything new.",
    );
    await expect(notice.getByRole("link", { name: "Give it more storage" })).toHaveAttribute(
      "href",
      // Profile is the configuration's first section, so its address names none.
      `/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/configuration`,
    );
  });

  test("an agent just under the critical level never reads as 90% full", async ({ page }) => {
    const used = Math.round(0.896 * 20 * GIB);
    await openOverview(page, {
      ...movableAgent(),
      status: "RUNNING",
      volume_used_bytes: used,
      volume_available_bytes: 20 * GIB - used,
      volume_measured_at: "2026-12-10T09:00:00Z",
    });

    const notice = page.getByTestId("agent-storage-full-notice");
    await expect(notice).toHaveAttribute("data-level", "warning");
    await expect(notice).toContainText("Maya has used 89% of its storage (17.9 GiB of 20 GiB).");
  });

  test("someone who can't change storage is told an agent is almost out of it and who can help", async ({ page }) => {
    await openOverview(page, {
      ...mockAgent,
      status: "RUNNING",
      volume_used_bytes: 19 * GIB,
      volume_available_bytes: 1 * GIB,
      volume_measured_at: "2026-12-10T09:00:00Z",
    });

    const notice = page.getByTestId("agent-storage-full-notice");
    await expect(notice).toHaveAttribute("data-level", "critical");
    await expect(notice).toContainText("Maya is almost out of storage: it has used 95% (19 GiB of 20 GiB).");
    await expect(notice).toContainText("Ask an owner or admin to give it more storage.");
    await expect(notice.getByRole("link")).toHaveCount(0);
  });
});
