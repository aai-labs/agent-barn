import { expect, Page, test } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import UserContext from "../fixtures/user-context.json";
import { DataSupport } from "../pages/data-support/data-support.po";

const TEAM = ["Ava", "Ben", "Cleo", "Dan"].map((name, index) => ({
  id: `44444444-4444-4444-8444-44444444444${index}`,
  name,
}));
const NORA = { id: "33333333-3333-4333-8333-333333333333", name: "Nora" };

function hoursAgo(hours: number) {
  return new Date(Date.now() - hours * 60 * 60 * 1000).toISOString();
}

function destination(host: string, fields: object = {}) {
  const now = new Date().toISOString();
  return {
    agent_id: NORA.id,
    agent_name: NORA.name,
    host,
    provider: null,
    route: "PROXY",
    outcome: "ALLOWED",
    connections: 1,
    first_seen_at: now,
    last_seen_at: now,
    ...fields,
  };
}

async function openSettings(
  page: Page,
  {
    mode = "OFF",
    role = "OWNER",
    destinations = [],
    truncated = false,
    failChange = false,
    toRestart = [],
    failStart,
  }: {
    mode?: string;
    role?: string;
    destinations?: object[];
    truncated?: boolean;
    failChange?: boolean;
    toRestart?: (typeof NORA)[];
    failStart?: string;
  } = {},
) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({
    userContext: {
      ...UserContext,
      is_platform_admin: false,
      organization_users: UserContext.organization_users.map((membership) => ({ ...membership, role })),
    },
  });
  await data.users.interceptGetOrganizationsRequest();
  await data.organizations.interceptGetOrganization();

  const changes: unknown[] = [];
  let current = { mode, can_manage: true, agents_to_restart: toRestart };
  const base = `**/api/v1/organizations/${TEST_ORG_ID}/network-access`;
  await page.route(base, async (route) => {
    if (route.request().method() === "PUT") {
      if (failChange) return route.fulfill({ status: 500, json: { detail: "The change could not be saved." } });
      const body = route.request().postDataJSON();
      changes.push(body);
      current = { ...current, ...body, agents_to_restart: [NORA] };
    }
    return route.fulfill({ json: current });
  });
  await page.route(`${base}/destinations`, (route) =>
    route.fulfill({ json: { since: "2026-12-01T00:00:00Z", truncated, items: destinations } }),
  );
  const restarts: string[] = [];
  for (const { id, name } of toRestart) {
    await data.agents.interceptStopAgentRequest({ agentId: id });
    await data.agents.interceptStartAgentRequest({ agentId: id, status: name === failStart ? 500 : 200 });
  }
  page.on("request", (request) => {
    const [, id, action] = /agents\/([^/]+)\/(stop|start)$/.exec(request.url()) ?? [];
    const name = toRestart.find((agent) => agent.id === id)?.name;
    if (!name) return;
    restarts.push(`${action} ${name}`);
    current = { ...current, agents_to_restart: current.agents_to_restart.filter((agent) => agent.id !== id) };
  });
  await page.goto(`/dashboard/${TEST_ORG_ID}/settings?tab=network-access`);

  return {
    changes,
    restarts,
    restart: page.getByRole("region", { name: "Agents to restart" }),
    toggle: page.getByRole("switch", { name: "Watch where Agents connect" }),
    dialog: page.getByRole("dialog"),
    table: page.getByRole("table", { name: "Destinations" }),
  };
}

test.describe("Settings · Network access", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("an Owner turns Watch on after confirming, and sees which Agents to restart", async ({ page }) => {
    const { changes, toggle, dialog } = await openSettings(page);
    await expect(page.getByText("Turn Watch on to see where your Agents connect.")).toBeVisible();

    await toggle.click();
    await expect(dialog).toContainText("Running Agents aren't restarted for you");
    expect(changes).toEqual([]);
    await dialog.getByRole("button", { name: "Turn on" }).click();

    await expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(changes).toEqual([{ mode: "WATCH" }]);
    const restart = page.getByRole("region", { name: "Agents to restart" });
    await expect(restart).toContainText("Restart these Agents to start watching them");
    await expect(restart.getByRole("link", { name: "Nora" })).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/agents/${NORA.id}`,
    );
  });

  test("Restart all restarts every Agent on the list, after confirming", async ({ page }) => {
    const { restart, restarts, dialog } = await openSettings(page, { mode: "WATCH", toRestart: TEAM });

    await restart.getByRole("button", { name: "Restart all" }).click();
    await expect(dialog).toContainText("Restart 4 Agents?");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
    expect(restarts).toEqual([]);

    await restart.getByRole("button", { name: "Restart all" }).click();
    await dialog.getByRole("button", { name: "Restart all" }).click();

    await expect(page.getByText("Restart these Agents to start watching them")).toBeHidden();
    await expect(restart).toBeHidden();
    expect([...restarts].sort()).toEqual(
      ["start", "stop"].flatMap((action) => TEAM.map(({ name }) => `${action} ${name}`)),
    );
    for (const { name } of TEAM) {
      expect(restarts.indexOf(`stop ${name}`)).toBeLessThan(restarts.indexOf(`start ${name}`));
    }
  });

  test("an Agent that doesn't restart stays named, and the others still restart", async ({ page }) => {
    const { restart, restarts, dialog } = await openSettings(page, {
      mode: "WATCH",
      toRestart: TEAM,
      failStart: "Ben",
    });

    await restart.getByRole("button", { name: "Restart all" }).click();
    await dialog.getByRole("button", { name: "Restart all" }).click();

    await expect(restart).toContainText("couldn't be restarted");
    await expect(restart.getByRole("button")).toHaveCount(0);
    await expect(restart.getByRole("link")).toHaveText(["Ben"]);
    expect(restarts).toContain("start Dan");
  });

  test("cancelling leaves Watch on, and turning it off is confirmed too", async ({ page }) => {
    const { changes, toggle, dialog } = await openSettings(page, { mode: "WATCH" });

    await toggle.click();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(changes).toEqual([]);

    await toggle.click();
    await dialog.getByRole("button", { name: "Turn off" }).click();
    await expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(changes).toEqual([{ mode: "OFF" }]);
  });

  test("a change that fails is reported and the mode stays", async ({ page }) => {
    const { toggle, dialog } = await openSettings(page, { failChange: true });

    await toggle.click();
    await dialog.getByRole("button", { name: "Turn on" }).click();

    await expect(page.getByText("The change could not be saved.")).toBeVisible();
    await expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  test("destinations say who connected, through what, and what was refused", async ({ page }) => {
    const { table } = await openSettings(page, {
      mode: "WATCH",
      truncated: true,
      destinations: [
        destination("api.github.com", { provider: "github", route: "GATEWAY", connections: 1200 }),
        destination("169.254.169.254", { outcome: "REFUSED" }),
      ],
    });

    const github = table.getByRole("row", { name: /api\.github\.com/ });
    await expect(github).toContainText("Through GitHub");
    await expect(github).toContainText("Nora");
    await expect(github).not.toContainText("Refused");
    await expect(table.getByRole("row", { name: /169\.254\.169\.254/ })).toContainText("Refused");
    await expect(page.getByText("Only the 2 most recent destinations are shown.")).toBeVisible();
  });

  for (const width of [1280, 390]) {
    test(`destinations say when they were first and last seen at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      const { table } = await openSettings(page, {
        mode: "WATCH",
        destinations: [destination("api.github.com", { first_seen_at: hoursAgo(5 * 24), last_seen_at: hoursAgo(2) })],
      });

      const seen = table.getByRole("row", { name: /api\.github\.com/ }).locator("time:visible");
      await expect(seen).toHaveText(["5 days ago", "2 hours ago"]);
      await expect(table.getByText(/first seen/i).filter({ visible: true })).toHaveCount(1);
      const overflow = await table.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(overflow).toBeLessThanOrEqual(0);
    });
  }

  test("a Member does not get the section", async ({ page }) => {
    await openSettings(page, { role: "MEMBER" });

    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Templates");
    await expect(page.getByRole("complementary").getByRole("link", { name: "Network access" })).toHaveCount(0);
  });
});
