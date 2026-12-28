import { expect, test, type Page } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { TEST_ORG_ID } from "../constants";
import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { mockAnomaly } from "../pages/data-support/anomaly-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { OrganizationAnomaliesPage } from "../pages/organization-anomalies-page.po";

test.use({ storageState: { cookies: [], origins: [] } });

const REX_ID = "44444444-4444-4444-8444-444444444444";

function contextWithRole(role: string) {
  return {
    ...UserContext,
    is_platform_admin: false,
    organization_users: UserContext.organization_users.map((membership) => ({ ...membership, role })),
  };
}

const ITEMS = [
  mockAnomaly({
    agent_id: MOCK_AGENT_ID,
    agent_name: "Maya",
    signal: "NEW_DESTINATION",
    subject: "paste.example.com",
    classification_state: "CLASSIFIED",
    classification: { category: "RISKY_ACTION", severity: "CRITICAL", unusual_probability: 0.95 },
  }),
  mockAnomaly({ agent_id: REX_ID, agent_name: "Rex" }),
];

async function open(
  page: Page,
  {
    role = "OWNER",
    detection = {},
  }: { role?: string; detection?: { tierAllows?: boolean; platformEnabled?: boolean } } = {},
) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: contextWithRole(role) });
  await data.users.interceptGetOrganizationsRequest();
  await data.agents.interceptGetAgentsRequest({
    body: {
      page: 1,
      page_size: 50,
      total: 2,
      items: [
        { ...mockAgent, name: "Maya", allowed_actions: mockAgentAllowedActions },
        { ...mockAgent, id: REX_ID, name: "Rex", allowed_actions: mockAgentAllowedActions },
      ],
    },
  });
  await data.anomalies.interceptDetection(detection);
  const mock = await data.anomalies.interceptOrganization({ anomalies: ITEMS.map((item) => ({ ...item })) });
  const anomaliesPage = new OrganizationAnomaliesPage(page);
  await anomaliesPage.goto();
  return { mock, anomaliesPage };
}

// Nothing until the page has asked for the list, so a poll waits for the first request.
function lastListQuery(mock: { requests: { method: string; url: URL }[] }): URLSearchParams | undefined {
  return mock.requests.filter((request) => request.method === "GET").at(-1)?.url.searchParams;
}

test.describe("Organization · Unusual activity", () => {
  test("Owners see every Agent's flagged activity, each naming its Agent", async ({ page }) => {
    const { anomaliesPage } = await open(page);

    await expect(page.getByRole("heading", { name: "Unusual activity" })).toBeVisible();
    await expect(anomaliesPage.anomalies()).toHaveCount(2);
    const maya = anomaliesPage.anomalies().filter({ hasText: "paste.example.com" });
    await expect(maya).toContainText("Critical severity");
    await expect(maya.getByRole("link", { name: "Maya" })).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=unusual-activity`,
    );
    await expect(anomaliesPage.anomalies().filter({ hasText: "Rex" })).toHaveCount(1);
  });

  test("the list starts with what still needs review", async ({ page }) => {
    const { mock } = await open(page);

    await expect.poll(() => lastListQuery(mock)?.getAll("status")).toEqual(["NEW", "ACKNOWLEDGED"]);
  });

  test("filters narrow the list by status, severity and Agent", async ({ page }) => {
    const { mock, anomaliesPage } = await open(page);

    await anomaliesPage.filter("Status", "Resolved");
    await expect.poll(() => lastListQuery(mock)?.getAll("status")).toEqual(["RESOLVED"]);

    await anomaliesPage.filter("Status", "Any status");
    await expect.poll(() => lastListQuery(mock)?.getAll("status")).toEqual([]);

    await anomaliesPage.filter("Severity", "Critical");
    await expect.poll(() => lastListQuery(mock)?.get("severity")).toBe("CRITICAL");

    await anomaliesPage.filter("Agent", "Rex");
    await expect.poll(() => lastListQuery(mock)?.get("agent_id")).toBe(REX_ID);
  });

  test("an Owner resolves an item from the list", async ({ page }) => {
    const { mock, anomaliesPage } = await open(page);
    const item = anomaliesPage.anomalies().filter({ hasText: "Rex" });

    await item.getByRole("button", { name: "Resolve" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("radio", { name: "As expected" }).check();
    await dialog.getByRole("button", { name: "Resolve" }).click();

    const post = mock.requests.find((request) => request.method === "POST")!;
    expect(post.url.pathname).toContain(`/agents/${REX_ID}/anomalies/`);
    expect(post.body).toEqual({ outcome: "EXPECTED", note: null });
  });

  test("Owners find it in the navigation", async ({ page }) => {
    const { anomaliesPage } = await open(page);

    await expect(anomaliesPage.navLink()).toBeVisible();
  });

  test("nobody finds it or stays on it while the checks are off for the platform", async ({ page }) => {
    const { anomaliesPage } = await open(page, { detection: { platformEnabled: false } });

    await expect(page).toHaveURL(`/dashboard/${TEST_ORG_ID}`);
    await expect(anomaliesPage.navLink()).toHaveCount(0);
  });

  test("nobody finds it or stays on it while the organization's tier leaves the checks out", async ({ page }) => {
    const { anomaliesPage } = await open(page, { detection: { tierAllows: false } });

    await expect(page).toHaveURL(`/dashboard/${TEST_ORG_ID}`);
    await expect(anomaliesPage.navLink()).toHaveCount(0);
  });

  test("Members neither find it nor stay on it", async ({ page }) => {
    const { anomaliesPage } = await open(page, { role: "MEMBER" });

    await expect(page).toHaveURL(`/dashboard/${TEST_ORG_ID}`);
    await expect(anomaliesPage.navLink()).toHaveCount(0);
  });
});
