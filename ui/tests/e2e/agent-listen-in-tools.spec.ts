import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { AgentConfigurationPage } from "../pages/agent-configuration-page.po";
import {
  MOCK_AGENT_ID,
  mockAgent,
  mockAgentAllowedActions,
} from "../pages/data-support/agent-data-support.po";
import { AgentSizeDataSupport } from "../pages/data-support/agent-size-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const OWNER_ACTIONS = [...mockAgentAllowedActions, "agent.listen_in.manage"];
const TOOLS_URL = `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/listen-in-tools`;

async function openProfile(page: Page, agent: Record<string, unknown>) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  await data.agents.interceptGetAgentRequest({ body: agent });
  await data.agents.interceptGetAgentConfigurationRequest();
  await data.agents.interceptGetTemplatesRequest();
  await data.agents.interceptGetTemplateVersionsRequest();
  await new AgentSizeDataSupport(page).interceptOrganizationSizes({
    allowed: [],
  });
  await new AgentConfigurationPage(page).goto(MOCK_AGENT_ID, TEST_ORG_ID);
  return page.getByTestId("agent-listen-in-tools-tile");
}

/** Answers each save with the Agent as the API would, the change pending a restart. */
async function recordWrites(page: Page, agent: Record<string, unknown>) {
  const writes: { allowed_tools: string[] | null }[] = [];
  await page.route(TOOLS_URL, async (route) => {
    const body = route.request().postDataJSON() as {
      allowed_tools: string[] | null;
    };
    writes.push(body);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        ...agent,
        listen_in_allowed_tools: body.allowed_tools,
        pending_listen_in_tools: true,
      }),
    });
  });
  return writes;
}

test.describe("Agent listen-in tools", () => {
  test("an owner limits a running agent to web search and is told to restart", async ({
    page,
  }) => {
    const agent = {
      ...mockAgent,
      agent_type: "openclaw",
      listen_in_allowed_tools: null,
      pending_listen_in_tools: false,
      allowed_actions: OWNER_ACTIONS,
    };
    const writes = await recordWrites(page, agent);

    const tile = await openProfile(page, agent);
    const select = tile.getByRole("combobox", { name: "Listen-in tools" });
    await expect(select).toHaveValue("all");

    await select.selectOption("search");

    await expect(select).toHaveValue("search");
    await expect(
      page.getByTestId("agent-pending-listen-in-tools-note"),
    ).toHaveText("Pending: applies on restart");
    expect(writes).toEqual([
      { allowed_tools: ["web_search", "web_fetch", "x_search"] },
    ]);
  });

  test("an owner lists tools, and a bad name is caught before saving", async ({
    page,
  }) => {
    const agent = {
      ...mockAgent,
      agent_type: "hermes",
      listen_in_allowed_tools: null,
      pending_listen_in_tools: false,
      allowed_actions: OWNER_ACTIONS,
    };
    const writes = await recordWrites(page, agent);

    const tile = await openProfile(page, agent);
    await tile
      .getByRole("combobox", { name: "Listen-in tools" })
      .selectOption("custom");
    const input = page.getByTestId("agent-listen-in-tools-input");

    await input.fill("web_search\njira/get-issue");
    await expect(page.getByTestId("agent-listen-in-tools-error")).toBeVisible();
    await expect(page.getByTestId("agent-listen-in-tools-save")).toBeDisabled();

    await input.fill("web_search, read_file\nweb_search");
    await page.getByTestId("agent-listen-in-tools-save").click();

    await expect(page.getByTestId("agent-listen-in-tools-list")).toHaveText(
      "post_to_room, web_search, read_file",
    );
    expect(writes).toEqual([{ allowed_tools: ["web_search", "read_file"] }]);
  });

  test("an agent owner sees the setting but cannot change it", async ({
    page,
  }) => {
    const agent = {
      ...mockAgent,
      listen_in_allowed_tools: null,
      allowed_actions: mockAgentAllowedActions,
    };

    const tile = await openProfile(page, agent);

    await expect(tile.getByRole("combobox")).toHaveCount(0);
    await expect(page.getByTestId("agent-listen-in-tools-summary")).toHaveText(
      "All tools",
    );
  });
});
