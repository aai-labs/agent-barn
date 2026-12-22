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

const OWNER_ACTIONS = [...mockAgentAllowedActions, "agent.browser.manage"];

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
  return page.getByTestId("agent-browser-tile");
}

test.describe("Agent Browser setting", () => {
  test("an owner turns Browser on for a running agent and is told to restart", async ({
    page,
  }) => {
    const agent = {
      ...mockAgent,
      browser_enabled: false,
      pending_browser: false,
      allowed_actions: OWNER_ACTIONS,
    };
    const writes: { enabled: boolean }[] = [];
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/browser`,
      async (route) => {
        const body = route.request().postDataJSON() as { enabled: boolean };
        writes.push(body);
        const updated = {
          ...agent,
          browser_enabled: body.enabled,
          pending_browser: true,
        };
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(updated),
        });
      },
    );

    const tile = await openProfile(page, agent);
    const toggle = tile.getByRole("switch", { name: "Browser" });
    await expect(toggle).toHaveAttribute("aria-checked", "false");
    await expect(page.getByTestId("agent-pending-browser-note")).toHaveCount(0);

    await toggle.click();

    await expect(toggle).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("agent-pending-browser-note")).toHaveText(
      "Pending: applies on restart",
    );
    await expect(page.getByTestId("agent-pending-browser-restart")).toHaveText(
      /Restart to apply/,
    );
    expect(writes).toEqual([{ enabled: true }]);
  });

  test("a refusal for too little memory is shown and nothing changes", async ({
    page,
  }) => {
    const agent = {
      ...mockAgent,
      browser_enabled: false,
      allowed_actions: OWNER_ACTIONS,
    };
    const detail =
      "Browser needs a size with at least 2 GiB of memory, and Standard has less. Choose Medium or bigger for this agent first.";
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/browser`,
      (route) =>
        route.fulfill({
          status: 409,
          contentType: "application/json",
          body: JSON.stringify({ detail }),
        }),
    );

    const tile = await openProfile(page, agent);
    await tile.getByRole("switch", { name: "Browser" }).click();

    await expect(page.getByText(detail)).toBeVisible();
    await expect(tile.getByRole("switch", { name: "Browser" })).toHaveAttribute(
      "aria-checked",
      "false",
    );
  });

  test("an agent whose size shrank under Browser says it starts without one", async ({
    page,
  }) => {
    const tile = await openProfile(page, {
      ...mockAgent,
      browser_enabled: true,
      browser_size_too_small: true,
      allowed_actions: OWNER_ACTIONS,
    });

    await expect(
      tile.getByTestId("agent-browser-size-too-small"),
    ).toContainText("starts without a browser");
  });

  test("an agent whose storage shrank under Browser says it starts without one", async ({
    page,
  }) => {
    const tile = await openProfile(page, {
      ...mockAgent,
      browser_enabled: true,
      browser_storage_too_small: true,
      allowed_actions: OWNER_ACTIONS,
    });

    await expect(
      tile.getByTestId("agent-browser-storage-too-small"),
    ).toContainText("starts without a browser");
  });

  test("an agent editor sees the setting but cannot change it", async ({
    page,
  }) => {
    const tile = await openProfile(page, {
      ...mockAgent,
      browser_enabled: true,
    });

    await expect(tile).toContainText("On");
    await expect(tile.getByRole("switch")).toHaveCount(0);
  });

  test("a Hermes agent is offered the switch and needs only memory", async ({
    page,
  }) => {
    const tile = await openProfile(page, {
      ...mockAgent,
      agent_type: "hermes",
      allowed_actions: OWNER_ACTIONS,
    });

    await expect(tile.getByRole("switch", { name: "Browser" })).toBeVisible();
    await expect(tile).toContainText("at least 2 GiB of memory");
    await expect(tile).not.toContainText("storage");
  });
});
