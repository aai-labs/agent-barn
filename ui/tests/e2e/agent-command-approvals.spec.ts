import { expect, test, type Page } from "@playwright/test";

import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const PATTERNS = ["git push *", "rm -rf ./build"];

const SECTION = "Allowed commands";

/** Opens the Agent's settings, on Profile, with every request the settings make mocked. */
async function openSettings(page: Page, agent: Record<string, unknown>) {
  const dataSupport = new DataSupport(page);
  await dataSupport.auth.interceptRefreshRequest();
  await dataSupport.users.interceptGetUserContextRequest();
  await dataSupport.users.interceptGetOrganizationsRequest();
  await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, ...agent } });
  await dataSupport.agents.interceptGetAgentTemplateRequest();
  await dataSupport.agents.interceptGetTemplatesRequest();
  await dataSupport.agents.interceptGetTemplateVersionsRequest();
  await dataSupport.agents.interceptGetAgentConfigurationRequest();
  await dataSupport.agents.interceptGetConversationChannelsRequest();
  await dataSupport.agents.interceptGetModelsRequest();
  const approvals = await dataSupport.commandApprovals.interceptCommandApprovalRequests({
    agentId: MOCK_AGENT_ID,
    patterns: PATTERNS,
  });

  const agentDetailPage = new AgentDetailPage(page);
  await agentDetailPage.goto(MOCK_AGENT_ID);
  await agentDetailPage.configureButton().click();
  await agentDetailPage.openConfigurationSection("Profile");
  return { approvals, agentDetailPage };
}

/** Opens the Allowed commands section of the Agent's settings. */
async function openApprovals(page: Page, agent: Record<string, unknown>) {
  const { approvals, agentDetailPage } = await openSettings(page, agent);
  await agentDetailPage.openConfigurationSection(SECTION);
  return approvals;
}

function section(page: Page) {
  return page.getByRole("region", { name: SECTION });
}

test.describe("Allowed commands", () => {
  test("lists a running Hermes Agent's always-allowed commands", async ({ page }) => {
    await openApprovals(page, { agent_type: "hermes", status: "RUNNING" });

    for (const pattern of PATTERNS) await expect(section(page).getByText(pattern)).toBeVisible();
  });

  test("revoking a command confirms the restart and removes it", async ({ page }) => {
    const { revoked } = await openApprovals(page, { agent_type: "hermes", status: "RUNNING" });

    await section(page).getByRole("button", { name: "Revoke git push *" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("It restarts to apply this");
    await dialog.getByRole("button", { name: "Revoke and restart" }).click();

    await expect(dialog).toBeHidden();
    expect(revoked).toEqual(["git push *"]);
    await expect(section(page).getByText("git push *")).toHaveCount(0);
    await expect(section(page).getByText("rm -rf ./build")).toBeVisible();
  });

  test("asks to start a stopped Agent instead of listing", async ({ page }) => {
    await openApprovals(page, { agent_type: "hermes", status: "STOPPED" });

    await expect(section(page)).toContainText("Start the Agent to see the commands it always runs.");
    await expect(section(page).getByText("git push *")).toHaveCount(0);
  });

  test("is its own settings section, not part of Profile", async ({ page }) => {
    const { agentDetailPage } = await openSettings(page, { agent_type: "hermes", status: "RUNNING" });

    await expect(agentDetailPage.sectionLink(SECTION)).toBeVisible();
    await expect(section(page)).toHaveCount(0);
    await expect(page.getByText("git push *")).toHaveCount(0);
  });

  test("is not offered for an OpenClaw Agent, which never asks for approval", async ({ page }) => {
    const { agentDetailPage } = await openSettings(page, { agent_type: "openclaw", status: "RUNNING" });

    await expect(page.getByText("Full access — no approval prompts")).toBeVisible();
    await expect(agentDetailPage.sectionLink(SECTION)).toHaveCount(0);
    await expect(section(page)).toHaveCount(0);
  });

  test("is not offered for a Bot, whose commands are listed on its Agent", async ({ page }) => {
    const { agentDetailPage } = await openSettings(page, {
      agent_type: "hermes",
      status: "RUNNING",
      parent_agent_id: "0190f000-0000-7000-8000-0000000000b0",
    });

    await expect(agentDetailPage.sectionLink(SECTION)).toHaveCount(0);
  });

  test("someone who may only view the Agent sees the commands without revoking", async ({ page }) => {
    await openApprovals(page, {
      agent_type: "hermes",
      status: "RUNNING",
      allowed_actions: mockAgentAllowedActions.filter((action) => action !== "agent.update"),
    });

    await expect(section(page).getByText("git push *")).toBeVisible();
    await expect(section(page).getByRole("button", { name: /Revoke/ })).toHaveCount(0);
  });
});
