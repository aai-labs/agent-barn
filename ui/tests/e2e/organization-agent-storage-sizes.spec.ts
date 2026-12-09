import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { AgentConfigurationPage } from "../pages/agent-configuration-page.po";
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

async function signIn(page: Page) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  return data;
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

  test("an owner gives an agent more storage, and can't pick less than it has", async ({ page }) => {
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
    await expect(page.getByRole("option", { name: "Standard · 1 GiB (default) (smaller than it has)" })).toHaveAttribute(
      "data-disabled",
      "",
    );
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
});
