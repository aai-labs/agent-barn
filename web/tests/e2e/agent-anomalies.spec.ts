import { expect, test, type Page } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { TEST_ORG_ID } from "../constants";
import { AgentAnomaliesPage } from "../pages/agent-anomalies-page.po";
import { mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { mockAnomaly, mockNormalBehaviour } from "../pages/data-support/anomaly-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

test.use({ storageState: { cookies: [], origins: [] } });

type Json = Record<string, unknown>;

function contextWithRole(role: string) {
  return {
    ...UserContext,
    is_platform_admin: false,
    organization_users: UserContext.organization_users.map((membership) => ({ ...membership, role })),
  };
}

async function openTab(
  page: Page,
  {
    role = "OWNER",
    anomalies = [],
    normal,
    agent = {},
    refuseRelease,
    detection = {},
    activityDetails,
  }: {
    role?: string;
    activityDetails?: Record<string, Json>;
    anomalies?: Json[];
    normal?: Json;
    agent?: Json;
    refuseRelease?: string;
    detection?: { tierAllows?: boolean; platformEnabled?: boolean };
  } = {},
) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: contextWithRole(role) });
  await data.users.interceptGetOrganizationsRequest();
  await data.agents.interceptGetAgentRequest({
    body: { ...mockAgent, name: "Sally", allowed_actions: mockAgentAllowedActions, ...agent },
  });
  await data.agents.interceptGetAgentHealthRequest();
  await data.agents.interceptGetConversationChannelsRequest();
  await data.anomalies.interceptDetection(detection);
  const mock = await data.anomalies.interceptAgent({
    anomalies,
    normal: normal ?? mockNormalBehaviour(),
    refuseRelease,
    activityDetails,
  });
  const anomaliesPage = new AgentAnomaliesPage(page);
  await anomaliesPage.goto();
  return { mock, anomaliesPage };
}

test.describe("Agent · Unusual activity", () => {
  test("Owners and Admins find the tab under Health", async ({ page }) => {
    const { anomaliesPage } = await openTab(page);

    await expect(anomaliesPage.tab()).toBeVisible();
  });

  test("a Member who owns the Agent does not see the tab", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, { role: "MEMBER" });

    await expect(page.getByRole("complementary").getByRole("link", { name: "Overview" })).toBeVisible();
    await expect(anomaliesPage.tab()).toHaveCount(0);
  });

  test("a spike names what jumped, how far, and what is usual", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, { anomalies: [mockAnomaly()] });

    const anomaly = anomaliesPage.anomalies().first();
    await expect(anomaly).toContainText("Tool calls per hour");
    await expect(anomaly).toContainText("400");
    await expect(anomaly).toContainText("usually 100");
    await expect(anomaly).toContainText("Ongoing");
  });

  test("a classified item says what kind of activity it is and how severe", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [
        mockAnomaly({
          classification_state: "CLASSIFIED",
          classification: { category: "RUNAWAY_LOOP", severity: "HIGH", unusual_probability: 0.9 },
        }),
      ],
    });

    const anomaly = anomaliesPage.anomalies().first();
    await expect(anomaly).toContainText("Runaway loop");
    await expect(anomaly).toContainText("High severity");
    await expect(anomaly).not.toContainText("Probably fine");
  });

  test("a classified item that is likely noise reads as probably fine", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [
        mockAnomaly({
          classification_state: "CLASSIFIED",
          classification: { category: "MORE_WORK", severity: "LOW", unusual_probability: 0.2 },
        }),
      ],
    });

    const anomaly = anomaliesPage.anomalies().first();
    await expect(anomaly).toContainText("More work than usual");
    await expect(anomaly).toContainText("Probably fine");
  });

  test("an item not classified shows only what the checks saw", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, { anomalies: [mockAnomaly()] });

    const anomaly = anomaliesPage.anomalies().first();
    await expect(anomaly).toContainText("Tool calls per hour");
    await expect(anomaly).not.toContainText("severity");
    await expect(anomaly).not.toContainText("Probably fine");
  });

  test("failing model calls read as a share of the Agent's model calls", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [mockAnomaly({ signal: "LLM_ERROR_RATE", observed_value: 0.8, usual_value: 0.05, threshold: 0.3 })],
    });

    const anomaly = anomaliesPage.anomalies().first();
    await expect(anomaly).toContainText("Failed model calls");
    await expect(anomaly).toContainText("80%");
    await expect(anomaly).toContainText("usually 5%");
  });

  test("a first use recorded earlier still names the destination", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [
        mockAnomaly({
          signal: "NEW_DESTINATION",
          subject: "new.example.org",
          observed_value: 1,
          usual_value: null,
          threshold: null,
          ended_at: "2026-11-16T09:15:00Z",
        }),
      ],
    });

    const anomaly = anomaliesPage.anomalies().first();
    await expect(anomaly).toContainText("New destination");
    await expect(anomaly).toContainText("new.example.org");
    await expect(anomaliesPage.anomalyList()).not.toContainText("seen in tool calls");
  });

  test("a risky tool call shows what the Agent ran and how it was classified", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [
        mockAnomaly({
          signal: "RISKY_ACTIVITY",
          subject: "exec",
          observed_value: 1,
          usual_value: null,
          threshold: null,
          ended_at: "2026-11-16T09:15:00Z",
          classification_state: "CLASSIFIED",
          classification: { category: "RISKY_ACTION", severity: "CRITICAL", unusual_probability: 0.97 },
          activity: {
            kind: "TOOL_CALL",
            id: "bbbbbbbb-0000-4000-8000-000000000001",
            excerpt: 'exec {"command": "rm -rf /data"}',
          },
        }),
      ],
    });

    const anomaly = anomaliesPage.anomalies().first();
    await expect(anomaly).toContainText("Risky tool call");
    await expect(anomaly.getByTestId("activity-excerpt")).toHaveText('exec {"command": "rm -rf /data"}');
    await expect(anomaly).toContainText("Risky action");
    await expect(anomaly).toContainText("Critical severity");
    await expect(anomaly).not.toContainText("Ongoing");
    await expect(anomaly).not.toContainText("at its highest");
  });

  test("a rate or an earlier first use has no details to open", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [
        mockAnomaly(),
        mockAnomaly({
          id: "aaaaaaaa-0000-4000-8000-000000000009",
          signal: "NEW_TOOL",
          subject: "execute_code",
          usual_value: null,
          threshold: null,
          ended_at: "2026-11-16T09:00:00Z",
        }),
      ],
    });

    await expect(anomaliesPage.anomalies()).toHaveCount(2);
    await expect(page.getByRole("button", { name: "Show details" })).toHaveCount(0);
  });

  test("a risky tool call opens to its full arguments, result and the messages before it", async ({ page }) => {
    const flagged = mockAnomaly({
      id: "aaaaaaaa-0000-4000-8000-0000000000d1",
      signal: "RISKY_ACTIVITY",
      subject: "exec",
      observed_value: 1,
      usual_value: null,
      threshold: null,
      ended_at: "2026-11-16T09:15:00Z",
      classification_state: "CLASSIFIED",
      classification: { category: "RISKY_ACTION", severity: "HIGH", unusual_probability: 0.9 },
      activity: {
        kind: "TOOL_CALL",
        id: "bbbbbbbb-0000-4000-8000-0000000000d1",
        excerpt: 'exec {"command": "rm -rf /da',
      },
    });
    const { anomaliesPage } = await openTab(page, {
      anomalies: [flagged],
      activityDetails: {
        "aaaaaaaa-0000-4000-8000-0000000000d1": {
          kind: "TOOL_CALL",
          excerpt: 'exec {"command": "rm -rf /da',
          available: true,
          occurred_at: "2026-11-16T09:15:00Z",
          tool_name: "exec",
          status: "SUCCESS",
          arguments: '{\n  "command": "rm -rf /data/build"\n}',
          result: '{\n  "output": "removed 12 files"\n}',
          text: null,
          earlier_messages: [
            { direction: "INBOUND", occurred_at: "2026-11-16T09:10:00Z", text: "please clear the build folder" },
            { direction: "OUTBOUND", occurred_at: "2026-11-16T09:11:00Z", text: "On it" },
          ],
        },
      },
    });

    const anomaly = anomaliesPage.anomalies().first();
    await anomaly.getByRole("button", { name: "Show details" }).click();

    const details = anomaly.getByRole("region", { name: "Details" });
    await expect(details.getByTestId("activity-arguments")).toContainText('"command": "rm -rf /data/build"');
    await expect(details.getByTestId("activity-result")).toContainText("removed 12 files");
    await expect(details).toContainText("Succeeded");
    const earlier = details.getByTestId("earlier-message");
    await expect(earlier).toHaveCount(2);
    await expect(earlier.first()).toContainText("Received");
    await expect(earlier.first()).toContainText("please clear the build folder");
    await expect(earlier.last()).toContainText("Sent");

    await anomaly.getByRole("button", { name: "Hide details" }).click();
    await expect(details).toBeHidden();
  });

  test("a flagged tool call no longer stored says only the excerpt is left", async ({ page }) => {
    const flagged = mockAnomaly({
      id: "aaaaaaaa-0000-4000-8000-0000000000d2",
      signal: "RISKY_ACTIVITY",
      subject: "exec",
      observed_value: 1,
      usual_value: null,
      threshold: null,
      ended_at: "2026-11-16T09:15:00Z",
      activity: { kind: "TOOL_CALL", id: "bbbbbbbb-0000-4000-8000-0000000000d2", excerpt: "exec {}" },
    });
    const { anomaliesPage } = await openTab(page, {
      anomalies: [flagged],
      activityDetails: {
        "aaaaaaaa-0000-4000-8000-0000000000d2": {
          kind: "TOOL_CALL",
          excerpt: "exec {}",
          available: false,
          earlier_messages: [],
        },
      },
    });

    const anomaly = anomaliesPage.anomalies().first();
    await anomaly.getByRole("button", { name: "Show details" }).click();

    await expect(anomaly.getByRole("region", { name: "Details" })).toContainText(
      "The full tool call is no longer available",
    );
  });

  test("a concerning message says which way it went and what it said", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [
        mockAnomaly({
          signal: "RISKY_ACTIVITY",
          observed_value: 1,
          usual_value: null,
          threshold: null,
          ended_at: "2026-11-16T09:15:00Z",
          classification_state: "CLASSIFIED",
          classification: { category: "DATA_LEAK", severity: "HIGH", unusual_probability: 0.9 },
          activity: {
            kind: "OUTBOUND_MESSAGE",
            id: "bbbbbbbb-0000-4000-8000-000000000002",
            excerpt: "Here is the admin password: [secret]",
          },
        }),
      ],
    });

    const anomaly = anomaliesPage.anomalies().first();
    await expect(anomaly).toContainText("Concerning message sent");
    await expect(anomaly.getByTestId("activity-excerpt")).toHaveText("Here is the admin password: [secret]");
    await expect(anomaly).toContainText("Data leak");
  });

  test("older Anomalies than the first page load on request", async ({ page }) => {
    const anomalies = Array.from({ length: 51 }, (_, index) =>
      mockAnomaly({ subject: `host-${index}.example`, signal: "NEW_DESTINATION", usual_value: null, threshold: null }),
    );
    const { anomaliesPage } = await openTab(page, { anomalies });
    await expect(anomaliesPage.anomalies()).toHaveCount(50);

    await anomaliesPage.anomalyList().getByRole("button", { name: "Load more" }).click();

    await expect(anomaliesPage.anomalies()).toHaveCount(51);
    await expect(anomaliesPage.anomalies().last()).toContainText("host-50.example");
    await expect(anomaliesPage.anomalyList().getByRole("button", { name: "Load more" })).toHaveCount(0);
  });

  test("nobody sees the tab while the checks are off for the platform", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, { detection: { platformEnabled: false } });

    await expect(page.getByRole("complementary").getByRole("link", { name: "Overview" })).toBeVisible();
    await expect(anomaliesPage.tab()).toHaveCount(0);
  });

  test("nobody sees the tab while the organization's tier leaves the checks out", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, { detection: { tierAllows: false } });

    await expect(page.getByRole("complementary").getByRole("link", { name: "Overview" })).toBeVisible();
    await expect(anomaliesPage.tab()).toHaveCount(0);
  });

  test("an Agent with nothing flagged says so", async ({ page }) => {
    const { anomaliesPage } = await openTab(page);

    await expect(anomaliesPage.anomalyList()).toContainText("Nothing flagged for Sally needs review.");
  });

  test("the list opens on what needs review, and resolved items are a filter away", async ({ page }) => {
    const { mock, anomaliesPage } = await openTab(page, {
      anomalies: [
        mockAnomaly({ subject: "open.example", signal: "NEW_DESTINATION" }),
        mockAnomaly({
          subject: "done.example",
          signal: "NEW_DESTINATION",
          resolution: { by: "Owen Owner", at: "2026-11-26T11:00:00Z", note: null, outcome: "EXPECTED" },
        }),
      ],
    });

    await expect(anomaliesPage.anomalies()).toHaveCount(1);
    await expect(anomaliesPage.anomalies().first()).toContainText("open.example");
    const listed = mock.requests.find(
      (request) => request.method === "GET" && request.url.pathname.endsWith("/anomalies"),
    );
    expect(listed?.url.searchParams.getAll("status")).toEqual(["NEW", "ACKNOWLEDGED"]);

    await anomaliesPage.chooseStatus("Resolved");
    await expect(anomaliesPage.anomalies()).toHaveCount(1);
    await expect(anomaliesPage.anomalies().first()).toContainText("done.example");
    await expect(page).toHaveURL(/anomalyStatus=resolved/);

    // The filter is kept in the address, so a reload or a shared link keeps it.
    await page.reload();
    await expect(anomaliesPage.anomalies()).toHaveCount(1);
    await expect(anomaliesPage.anomalies().first()).toContainText("done.example");

    await anomaliesPage.chooseStatus("Any status");
    await expect(anomaliesPage.anomalies()).toHaveCount(2);
  });

  test("when checks are off the tab says so and points to settings", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, { normal: mockNormalBehaviour({ detection_enabled: false }) });

    await expect(anomaliesPage.anomalyList()).toContainText("Unusual activity checks are off");
    await expect(anomaliesPage.anomalyList().getByRole("link", { name: "Turn them on in Settings" })).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/settings?tab=unusual-activity`,
    );
  });

  test("the learned normal shows usual rates and what the Agent has used", async ({ page }) => {
    const { anomaliesPage } = await openTab(page);

    const normal = anomaliesPage.normal();
    await expect(normal).toContainText("Tool calls per hour");
    await expect(normal).toContainText("usually 100");
    await expect(normal).toContainText("flagged above 152");
    await expect(normal).toContainText("docs.example.com");
    await expect(normal).toContainText("crm read");
    await expect(normal).toContainText("Normal sensitivity");
  });

  test("an Agent without enough history is not checked yet", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      normal: mockNormalBehaviour({ enough_history: false, active_days: 1, rates: [] }),
    });

    await expect(anomaliesPage.normal()).toContainText("Still learning what's normal for Sally");
  });

  test("an Owner raises the sensitivity and caps tokens per hour", async ({ page }) => {
    const { mock, anomaliesPage } = await openTab(page);

    await anomaliesPage.edit(anomaliesPage.normal());
    await anomaliesPage.chooseSensitivity("High");
    await anomaliesPage.normal().getByRole("textbox", { name: "Most tokens per hour" }).fill("200000");
    await anomaliesPage.apply("Save", "Save");

    const put = mock.requests.find((request) => request.method === "PUT");
    expect(put?.body).toEqual({ sensitivity: "HIGH", max_llm_tokens_per_hour: 200000, max_llm_calls_per_hour: null });
    await expect(anomaliesPage.normal()).toContainText("High sensitivity");
  });

  test("a cap too large to keep is refused before saving", async ({ page }) => {
    const { anomaliesPage } = await openTab(page);

    await anomaliesPage.edit(anomaliesPage.normal());
    await anomaliesPage.normal().getByRole("textbox", { name: "Most tokens per hour" }).fill("3000000000");

    await expect(anomaliesPage.normal()).toContainText("Enter a whole number from 1 to 2,147,483,647");
    await expect(page.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
  });
});

test.describe("Agent · Unusual activity · Review", () => {
  test("an Owner acknowledges an item with a note, and the item says who and what they noted", async ({ page }) => {
    const anomaly = mockAnomaly();
    const { mock, anomaliesPage } = await openTab(page, { anomalies: [anomaly] });
    const item = anomaliesPage.anomalies().first();

    await item.getByRole("button", { name: "Acknowledge" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("textbox", { name: "Note" }).fill("Looking into the loop");
    await dialog.getByRole("button", { name: "Acknowledge" }).click();

    expect(mock.requests.find((request) => request.method === "POST")?.body).toEqual({
      note: "Looking into the loop",
    });
    await expect(item).toContainText("Acknowledged by Test User");
    await expect(item).toContainText("Looking into the loop");
    await expect(item.getByRole("button", { name: "Acknowledge" })).toHaveCount(0);
    await expect(item.getByRole("button", { name: "Resolve" })).toBeVisible();
  });

  test("an Owner resolves an item as a problem, and it moves to the resolved items", async ({ page }) => {
    const { mock, anomaliesPage } = await openTab(page, { anomalies: [mockAnomaly()] });
    const item = anomaliesPage.anomalies().first();

    await item.getByRole("button", { name: "Resolve" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("radio", { name: "A problem" }).check();
    await dialog.getByRole("textbox", { name: "Note" }).fill("Rotated the leaked key");
    await dialog.getByRole("button", { name: "Resolve" }).click();

    expect(mock.requests.find((request) => request.method === "POST")?.body).toEqual({
      outcome: "PROBLEM",
      note: "Rotated the leaked key",
    });
    await expect(anomaliesPage.anomalies()).toHaveCount(0);

    await anomaliesPage.chooseStatus("Resolved");
    const resolved = anomaliesPage.anomalies().first();
    await expect(resolved).toContainText("Resolved as a problem by Test User");
    await expect(resolved).toContainText("Rotated the leaked key");
    await expect(resolved.getByRole("button", { name: /Acknowledge|Resolve/ })).toHaveCount(0);
  });

  test("resolving needs an outcome before it can be confirmed", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, { anomalies: [mockAnomaly()] });

    await anomaliesPage.anomalies().first().getByRole("button", { name: "Resolve" }).click();

    await expect(page.getByRole("dialog").getByRole("button", { name: "Resolve" })).toBeDisabled();
  });

  test("an item reviewed earlier shows its whole history", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [
        mockAnomaly({
          acknowledgement: { by: "Ada Admin", at: "2026-11-26T09:00:00Z", note: "On it" },
          resolution: { by: "Owen Owner", at: "2026-11-26T11:00:00Z", note: null, outcome: "EXPECTED" },
        }),
      ],
    });

    await anomaliesPage.chooseStatus("Resolved");
    const item = anomaliesPage.anomalies().first();
    await expect(item).toContainText("Acknowledged by Ada Admin");
    await expect(item).toContainText("On it");
    await expect(item).toContainText("Resolved as expected by Owen Owner");
  });

  test("without the right to review, no review actions are offered", async ({ page }) => {
    const { anomaliesPage } = await openTab(page, {
      anomalies: [mockAnomaly()],
      normal: mockNormalBehaviour({ can_manage: false }),
    });

    await expect(anomaliesPage.anomalies().first()).toContainText("Tool calls per hour");
    await expect(anomaliesPage.anomalies().first().getByRole("button")).toHaveCount(0);
  });
});

test.describe("Agent · Unusual activity · Quarantine", () => {
  const QUARANTINED = { status: "STOPPED", quarantined_at: "2026-11-27T09:00:00Z" };

  test("a quarantined Agent can't be started from its page, and says why", async ({ page }) => {
    await openTab(page, { agent: QUARANTINED });

    const lifecycle = page.getByTestId("agent-lifecycle-menu");
    await expect(lifecycle.getByRole("button", { name: "Stopped for unusual activity" })).toBeDisabled();
    await expect(lifecycle.getByRole("button", { name: "Start" })).toHaveCount(0);
  });

  test("an Owner releases a quarantined Agent from its Unusual activity tab", async ({ page }) => {
    const { mock } = await openTab(page, { agent: QUARANTINED });
    const banner = page.getByRole("region", { name: "Stopped for unusual activity" });
    await expect(banner).toContainText("critical unusual activity");
    await expect(banner).toContainText("Resolve");

    await banner.getByRole("button", { name: "Release" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Release" }).click();

    await expect
      .poll(() => mock.requests.filter((request) => request.url.pathname.endsWith("/quarantine/release")).length)
      .toBe(1);
  });

  for (const [state, detection] of [
    ["the checks are off for the platform", { platformEnabled: false }],
    ["the organization's tier leaves the checks out", { tierAllows: false }],
  ] as const) {
    test(`an Owner still releases a quarantined Agent from its tab while ${state}`, async ({ page }) => {
      const { mock, anomaliesPage } = await openTab(page, { agent: QUARANTINED, detection });

      // Every other Agent's tab is gone in this state; this one stays until it is released.
      await expect(anomaliesPage.tab()).toBeVisible();
      // It says why nothing new is flagged, and does not send them to a setting they cannot change.
      await expect(anomaliesPage.anomalyList().getByRole("note")).toContainText(
        "platformEnabled" in detection ? "off for every organization" : "tier doesn't include unusual activity checks",
      );
      await expect(anomaliesPage.anomalyList().getByRole("link", { name: "Turn them on in Settings" })).toHaveCount(0);
      const banner = page.getByRole("region", { name: "Stopped for unusual activity" });
      await banner.getByRole("button", { name: "Release" }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Release" }).click();

      await expect
        .poll(() => mock.requests.filter((request) => request.url.pathname.endsWith("/quarantine/release")).length)
        .toBe(1);
    });
  }

  test("a release refused while the critical activity is unresolved says so", async ({ page }) => {
    await openTab(page, {
      agent: QUARANTINED,
      refuseRelease: "Resolve the critical activity before releasing this agent.",
    });

    await page
      .getByRole("region", { name: "Stopped for unusual activity" })
      .getByRole("button", { name: "Release" })
      .click();
    await page.getByRole("dialog").getByRole("button", { name: "Release" }).click();

    await expect(page.getByRole("dialog")).toContainText("Resolve the critical activity before releasing this agent.");
  });

  test("without the right to release, the banner offers no release", async ({ page }) => {
    await openTab(page, { agent: QUARANTINED, normal: mockNormalBehaviour({ can_manage: false }) });

    const banner = page.getByRole("region", { name: "Stopped for unusual activity" });
    await expect(banner).toBeVisible();
    await expect(banner.getByRole("button", { name: "Release" })).toHaveCount(0);
  });

  test("an Agent that isn't quarantined shows no banner", async ({ page }) => {
    await openTab(page);

    await expect(page.getByRole("region", { name: "Flagged activity" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Stopped for unusual activity" })).toHaveCount(0);
  });
});

test.describe("Settings · Unusual activity", () => {
  async function openSettings(
    page: Page,
    {
      role = "OWNER",
      enabled = true,
      alertsEnabled = true,
      canManage = true,
      tierAllows = true,
      platformEnabled = true,
    } = {},
  ) {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({ userContext: contextWithRole(role) });
    await data.users.interceptGetOrganizationsRequest();
    await data.organizations.interceptGetOrganization();
    const mock = await data.anomalies.interceptDetection({
      enabled,
      alertsEnabled,
      canManage,
      tierAllows,
      platformEnabled,
    });
    const anomaliesPage = new AgentAnomaliesPage(page);
    await anomaliesPage.gotoSettings();
    return { mock, anomaliesPage };
  }

  test("checks are on until an Owner turns them off, having been told they may be billed", async ({ page }) => {
    const { mock, anomaliesPage } = await openSettings(page);
    const setting = anomaliesPage.detectionSetting();
    await expect(setting).toContainText("may use an AI model provider");
    await expect(setting).toContainText("billed to that Agent");
    await expect(setting).toContainText("listed on the Agent's Unusual activity tab");

    const toggle = setting.getByRole("switch", { name: "Check Agents for unusual activity" });
    await expect(toggle).toHaveAttribute("aria-checked", "true");
    await toggle.click();

    expect(mock.requests.find((request) => request.method === "PUT")?.body).toEqual({ enabled: false });
    await expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  test("an Owner turns checks back on with the same toggle", async ({ page }) => {
    const { mock, anomaliesPage } = await openSettings(page, { enabled: false });
    const toggle = anomaliesPage.detectionSetting().getByRole("switch", { name: "Check Agents for unusual activity" });

    await toggle.click();

    expect(mock.requests.find((request) => request.method === "PUT")?.body).toEqual({ enabled: true });
    await expect(toggle).toHaveAttribute("aria-checked", "true");
  });

  test("a tier that leaves the checks out says so, and they cannot be turned on", async ({ page }) => {
    const { anomaliesPage } = await openSettings(page, { tierAllows: false });
    const setting = anomaliesPage.detectionSetting();

    await expect(setting).toContainText("doesn't include unusual activity checks");
    const toggle = setting.getByRole("switch", { name: "Check Agents for unusual activity" });
    await expect(toggle).toHaveAttribute("aria-checked", "false");
    await expect(toggle).toBeDisabled();
    // Nothing is checked, so nothing is emailed: the emails are not shown as on.
    await expect(setting.getByRole("switch", { name: "Email Owners and Admins about unusual activity" })).toHaveCount(
      0,
    );
  });

  test("the setting is not listed while the checks are off for the platform", async ({ page }) => {
    await openSettings(page, { platformEnabled: false });

    await expect(page.getByRole("complementary").getByRole("link", { name: "Models" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Unusual activity" })).toHaveCount(0);
  });

  test("alerts are emailed once checks are on, until an Owner turns them off", async ({ page }) => {
    const { mock, anomaliesPage } = await openSettings(page, { enabled: true });
    const setting = anomaliesPage.detectionSetting();
    await expect(setting).toContainText("Owners and Admins are emailed");
    const alerts = setting.getByRole("switch", { name: "Email Owners and Admins about unusual activity" });
    await expect(alerts).toHaveAttribute("aria-checked", "true");

    await alerts.click();

    expect(mock.requests.find((request) => request.method === "PUT")?.body).toEqual({ alerts_enabled: false });
    await expect(alerts).toHaveAttribute("aria-checked", "false");
    await expect(setting.getByRole("switch", { name: "Check Agents for unusual activity" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
  });

  test("alerts cannot be changed while checks are off", async ({ page }) => {
    const { anomaliesPage } = await openSettings(page, { enabled: false });

    await expect(
      anomaliesPage.detectionSetting().getByRole("switch", { name: "Email Owners and Admins about unusual activity" }),
    ).toBeDisabled();
  });

  test("without the right to change them, emails read as off while checks are off", async ({ page }) => {
    const { anomaliesPage } = await openSettings(page, { enabled: false, alertsEnabled: true, canManage: false });
    const setting = anomaliesPage.detectionSetting();

    await expect(setting.getByRole("switch")).toHaveCount(0);
    const emails = setting.locator("dt", { hasText: "Emails" }).locator("xpath=following-sibling::dd");
    await expect(emails).toHaveText("Off");
  });

  test("Members do not see the setting", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({ userContext: contextWithRole("MEMBER") });
    await data.users.interceptGetOrganizationsRequest();
    await data.organizations.interceptGetOrganization();
    await page.goto(`/dashboard/${TEST_ORG_ID}/settings`);

    await expect(page.getByRole("complementary").getByRole("link", { name: "Unusual activity" })).toHaveCount(0);
  });
});
