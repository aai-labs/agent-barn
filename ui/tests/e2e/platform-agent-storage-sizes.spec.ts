import { expect, test } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { AgentStorageSizesSettingsPage } from "../pages/agent-storage-sizes-settings-page.po";
import {
  AgentStorageSizeDataSupport,
  mockStorageSize,
  STANDARD_STORAGE_SIZE_ID,
} from "../pages/data-support/agent-storage-size-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { mockPlatformAgent, PlatformAgentDataSupport } from "../pages/data-support/platform-agent-data-support.po";
import { PlatformAgentsPage } from "../pages/platform-agents-page.po";

const GIB = 1024 ** 3;
const MEDIUM_ID = "33333333-3333-4333-8333-00000000000a";
const LARGE_ID = "33333333-3333-4333-8333-00000000000b";

test.describe("Platform Agent storage (platform_admin)", () => {
  let storagePage: AgentStorageSizesSettingsPage;
  let storage: AgentStorageSizeDataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    storagePage = new AgentStorageSizesSettingsPage(page);
    storage = new AgentStorageSizeDataSupport(page);
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({ userContext: { ...UserContext, is_platform_admin: true } });
    await data.users.interceptGetOrganizationsRequest();
  });

  test("lists the catalog with Standard at 1 GiB as the default", async ({ page }) => {
    await storage.intercept();

    await storagePage.goto();

    await expect(storagePage.heading()).toBeVisible();
    await expect(storagePage.row("Standard")).toContainText("Default");
    await expect(storagePage.row("Standard")).toContainText("1 GiB");
    await expect(storagePage.enabledSwitch("Standard")).toBeDisabled();
    await expect(page.getByRole("complementary").getByRole("link", { name: "Agent storage" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  test("adds a size, sending whole GiB as bytes", async () => {
    const { writes } = await storage.intercept();
    await storagePage.goto();

    await storagePage.addSize();
    await storagePage.fill({ Name: "Large", "Storage (GiB)": "20" });
    await storagePage.submit();

    await expect(storagePage.dialog()).toBeHidden();
    expect(writes).toEqual([{ method: "POST", body: { name: "Large", storage_bytes: 20 * GIB } }]);
    await expect(storagePage.row("Large")).toContainText("20 GiB");
  });

  test("refuses a size that isn't whole GiB before anything is sent", async () => {
    const { writes } = await storage.intercept();
    await storagePage.goto();

    await storagePage.addSize();
    await storagePage.fill({ Name: " ", "Storage (GiB)": "1.5" });
    await storagePage.submit();

    await expect(storagePage.dialog()).toContainText("Give the size a name.");
    await expect(storagePage.dialog()).toContainText("Enter whole GiB above 0 and up to 1024.");
    expect(writes).toEqual([]);
  });

  test("shows the API's refusal in the dialog and keeps the edit", async () => {
    await storage.intercept({ failWith: { status: 409, detail: "A storage size named 'Standard' already exists" } });
    await storagePage.goto();

    await storagePage.addSize();
    await storagePage.fill({ Name: "Standard", "Storage (GiB)": "5" });
    await storagePage.submit();

    await expect(storagePage.dialog().getByTestId("agent-storage-size-error")).toContainText("already exists");
    await expect(storagePage.field("Name")).toHaveValue("Standard");
  });

  test("edits a size, starting from what is saved", async () => {
    const { writes } = await storage.intercept();
    await storagePage.goto();

    await storagePage.openActions("Standard");
    await storagePage.action("Edit").click();
    await expect(storagePage.field("Storage (GiB)")).toHaveValue("1");
    await storagePage.fill({ "Storage (GiB)": "2" });
    await storagePage.submit();

    await expect(storagePage.dialog()).toBeHidden();
    expect(writes).toEqual([
      { method: "PATCH", id: STANDARD_STORAGE_SIZE_ID, body: { name: "Standard", storage_bytes: 2 * GIB } },
    ]);
  });

  test("makes another size the default after confirming, saying which agents get it", async () => {
    const { writes } = await storage.intercept({
      sizes: [
        mockStorageSize({ following_agent_count: 3 }),
        mockStorageSize({ id: LARGE_ID, name: "Large", storage_bytes: 20 * GIB, is_default: false, sort_order: 1 }),
      ],
    });
    await storagePage.goto();

    await storagePage.openActions("Large");
    await storagePage.action("Make default").click();
    await expect(storagePage.confirmDialog()).toContainText(
      "3 agents that follow Standard, in every organization, get Large",
    );
    await storagePage.confirm("Make default").click();

    await expect(storagePage.row("Large")).toContainText("Default");
    expect(writes).toEqual([{ method: "PATCH", id: LARGE_ID, body: { is_default: true } }]);
  });

  test("asks before disabling a size agents are on, since they keep it", async () => {
    const { writes } = await storage.intercept({
      sizes: [mockStorageSize(), mockStorageSize({ id: LARGE_ID, name: "Large", is_default: false, agent_count: 2 })],
    });
    await storagePage.goto();

    await storagePage.enabledSwitch("Large").click();
    await expect(storagePage.confirmDialog()).toContainText("2 agents on Large keep it");
    expect(writes).toEqual([]);
    await storagePage.confirm("Disable size").click();

    await expect(storagePage.enabledSwitch("Large")).toHaveAttribute("aria-checked", "false");
    expect(writes).toEqual([{ method: "PATCH", id: LARGE_ID, body: { enabled: false } }]);
  });

  test("deletes a size after confirming, and never offers to delete the default", async () => {
    const { writes } = await storage.intercept({
      sizes: [mockStorageSize(), mockStorageSize({ id: LARGE_ID, name: "Large", is_default: false })],
    });
    await storagePage.goto();

    await storagePage.openActions("Standard");
    await expect(storagePage.action("Delete")).toHaveCount(0);
    await storagePage.action("Edit").press("Escape");

    await storagePage.openActions("Large");
    await storagePage.action("Delete").click();
    await storagePage.confirmDelete().click();

    await expect(storagePage.row("Large")).toHaveCount(0);
    expect(writes).toEqual([{ method: "DELETE", id: LARGE_ID, body: undefined }]);
  });

  test("shows how many agents each size has, and offers to delete only one no agent is on", async () => {
    await storage.intercept({
      sizes: [
        mockStorageSize({ agent_count: 1, following_agent_count: 3 }),
        mockStorageSize({ id: MEDIUM_ID, name: "Medium", storage_bytes: 5 * GIB, is_default: false }),
        mockStorageSize({ id: LARGE_ID, name: "Large", is_default: false, agent_count: 2 }),
      ],
    });
    await storagePage.goto();

    await expect(storagePage.row("Standard")).toContainText("4 agents");
    await expect(storagePage.row("Medium")).toContainText("0 agents");
    await expect(storagePage.row("Large")).toContainText("2 agents");

    await storagePage.openActions("Large");
    await expect(storagePage.action("Delete")).toHaveAttribute("data-disabled", "");
    await expect(storagePage.actionNote()).toHaveText("Agents are on Large. Disable it instead.");
    await storagePage.action("Edit").press("Escape");
    await expect(storagePage.actionNote()).toHaveCount(0);

    await storagePage.openActions("Medium");
    await expect(storagePage.action("Delete")).not.toHaveAttribute("data-disabled", "");
    await expect(storagePage.actionNote()).toHaveCount(0);
  });

  test("warns that sizes aren't limits where the storage doesn't hold agents to them", async ({ page }) => {
    await storage.intercept({ sizesEnforced: false });

    await storagePage.goto();

    await expect(page.getByTestId("storage-not-enforced-notice")).toContainText(
      "This platform's storage doesn't hold agents to these sizes.",
    );
  });

  test("says nothing about limits where the storage holds agents to their size", async ({ page }) => {
    await storage.intercept({ sizesEnforced: true });

    await storagePage.goto();

    await expect(storagePage.row("Standard")).toBeVisible();
    await expect(page.getByTestId("storage-not-enforced-notice")).toHaveCount(0);
  });

  test("fits a phone without scrolling the page sideways", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await storage.intercept();

    await storagePage.goto();
    await expect(storagePage.row("Standard")).toBeVisible();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBe(0);
  });

  test("the Agents page shows each agent's storage and overrides it, refusing smaller sizes", async ({ page }) => {
    const medium = mockStorageSize({ id: MEDIUM_ID, name: "Medium", storage_bytes: 5 * GIB, is_default: false });
    const large = mockStorageSize({ id: LARGE_ID, name: "Large", storage_bytes: 20 * GIB, is_default: false });
    await storage.intercept({ sizes: [mockStorageSize(), medium, large] });
    const sally = mockPlatformAgent({
      agent_storage_size_id: MEDIUM_ID,
      agent_storage_size: { id: MEDIUM_ID, name: "Medium", storage_bytes: 5 * GIB, is_default: false },
      agent_storage_size_set_by_platform: false,
      provisioned_storage_bytes: 5 * GIB,
    });
    const { stored } = await new PlatformAgentDataSupport(page).intercept({ agents: [sally] });
    const writes: unknown[] = [];
    await page.route(`**/api/v1/platform/agents/${sally.id}/agent-storage-size`, async (route) => {
      writes.push(route.request().postDataJSON());
      Object.assign(stored[0], {
        agent_storage_size_id: LARGE_ID,
        agent_storage_size: { id: LARGE_ID, name: "Large", storage_bytes: 20 * GIB, is_default: false },
        agent_storage_size_set_by_platform: true,
      });
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(stored[0]) });
    });
    const agentsPage = new PlatformAgentsPage(page);

    await agentsPage.goto();
    await expect(agentsPage.row(sally.id)).toContainText("Medium · 5 GiB");

    await agentsPage.openStorageOverride(sally.name);
    const dialog = page.getByTestId("override-agent-storage-dialog");
    await expect(dialog).toContainText(`${sally.organization_name} can't change storage set here`);
    await dialog.getByRole("combobox", { name: "Storage" }).click();
    await expect(page.getByRole("option", { name: "Standard · 1 GiB (default) (smaller than it has)" })).toHaveAttribute(
      "data-disabled",
      "",
    );
    await page.getByRole("option", { name: "Large · 20 GiB" }).click();
    await dialog.getByRole("button", { name: "Set storage" }).click();

    await expect(dialog).toBeHidden();
    expect(writes).toEqual([{ agent_storage_size_id: LARGE_ID }]);
    await expect(agentsPage.row(sally.id)).toContainText("Large · 20 GiB");
  });

  test("the storage override says when the sizes can't be loaded, and retries", async ({ page }) => {
    await storage.intercept({ failToLoad: true });
    const sally = mockPlatformAgent();
    await new PlatformAgentDataSupport(page).intercept({ agents: [sally] });
    const agentsPage = new PlatformAgentsPage(page);

    await agentsPage.goto();
    await agentsPage.openStorageOverride(sally.name);

    const dialog = page.getByTestId("override-agent-storage-dialog");
    await expect(dialog).toContainText("Could not load storage sizes");
    await expect(dialog.getByRole("button", { name: "Try again" })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Set storage" })).toBeDisabled();
  });
});
