import { expect, test, type Page } from "@playwright/test";

import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { mockSchedule, type MockSchedule, MOCK_TOOLS } from "../pages/data-support/agent-schedule-data-support.po";
import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const BOT_ID = "0190f000-0000-7000-8000-0000000000b1";

// Tokyo keeps one offset all year, so times converted to and from UTC are the same in any season.
test.use({ storageState: { cookies: [], origins: [] }, timezoneId: "Asia/Tokyo", locale: "en-US" });

/** Opens the Agent's Schedules tab with the schedules given, every other read mocked. */
async function openSchedules(
  page: Page,
  {
    schedules,
    agent = {},
    sources,
    refuseEdits,
    skills,
  }: {
    schedules: MockSchedule[];
    agent?: Record<string, unknown>;
    sources?: Record<string, unknown>[];
    refuseEdits?: string;
    skills?: Record<string, string>[];
  },
) {
  const dataSupport = new DataSupport(page);
  await dataSupport.auth.interceptRefreshRequest();
  await dataSupport.users.interceptGetUserContextRequest();
  await dataSupport.users.interceptGetOrganizationsRequest();
  await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, ...agent } });
  await dataSupport.agents.interceptGetAgentHealthRequest();
  await dataSupport.agents.interceptGetAgentDiagnosticsRequest();
  await dataSupport.agents.interceptGetConversationChannelsRequest();
  await dataSupport.agents.interceptGetAgentConfigurationRequest();
  await dataSupport.agents.interceptGetModelsRequest();
  const mocked = await dataSupport.agentSchedules.interceptScheduleRequests({
    agentId: MOCK_AGENT_ID,
    schedules,
    sources,
    refuseEdits,
    skills,
  });

  await new AgentDetailPage(page).goto(MOCK_AGENT_ID);
  await page.getByRole("complementary").getByRole("link", { name: "Schedules", exact: true }).click();
  return mocked;
}

function editForm(page: Page) {
  return row(page, "blocker-scan").getByRole("form", { name: "Edit blocker-scan" });
}

function panel(page: Page) {
  return page.getByRole("region", { name: "Schedules" });
}

function row(page: Page, name: string) {
  return panel(page).getByRole("listitem", { name });
}

test.describe("Agent schedules", () => {
  test("lists each schedule with when it runs and what it last reported", async ({ page }) => {
    await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    const scan = row(page, "blocker-scan");
    await expect(scan).toContainText("Active");
    // 09:00 on the Agent's clock (UTC), in Tokyo.
    await expect(scan).toContainText("Every day at 6:00 PM");
    await expect(scan).toContainText("last ran 2 hours ago");
    await expect(scan).toContainText("Two blockers: PROJ-1 waits on review.");
    await expect(scan).not.toContainText("Mostly says nothing");
  });

  test("flags a schedule that mostly produces nothing, with the wakes and spend behind it", async ({ page }) => {
    await openSchedules(page, {
      schedules: [
        mockSchedule({
          agent_id: MOCK_AGENT_ID,
          name: "sprint-check",
          noisy: true,
          recent_runs: 42,
          silent_runs: 40,
          background_wakes: 41,
          background_spend: 3.5,
          last_output: null,
          last_output_at: null,
        }),
      ],
    });

    const check = row(page, "sprint-check");
    await expect(check).toContainText("Mostly says nothing");
    await expect(check).toContainText("40 of 42 runs in the past 7 days produced nothing to report");
    await expect(check).toContainText("41 background wakes costing $3.50");
    await expect(check).toContainText("No useful output in its recent runs.");
  });

  test("a schedule paused because of command approval says why and can't be resumed", async ({ page }) => {
    await openSchedules(page, {
      schedules: [
        mockSchedule({ agent_id: MOCK_AGENT_ID, state: "paused", needs_approvals_off: true }),
        mockSchedule({ agent_id: MOCK_AGENT_ID, id: "job-2", name: "paused-by-hand", state: "paused" }),
      ],
    });

    await expect(row(page, "blocker-scan")).toContainText("It can run again when command approval is off.");
    await expect(row(page, "blocker-scan").getByRole("button", { name: "Resume blocker-scan" })).toHaveCount(0);
    await expect(row(page, "blocker-scan").getByRole("button", { name: "Remove blocker-scan" })).toBeVisible();
    await expect(row(page, "paused-by-hand").getByRole("button", { name: "Resume paused-by-hand" })).toBeVisible();
  });

  test("a schedule whose runs fail says so, apart from runs that said nothing", async ({ page }) => {
    await openSchedules(page, {
      schedules: [
        mockSchedule({
          agent_id: MOCK_AGENT_ID,
          name: "inbox-sweep",
          recent_runs: 41,
          failed_runs: 30,
          silent_runs: 10,
          noisy: true,
          background_wakes: 0,
        }),
      ],
    });

    const sweep = row(page, "inbox-sweep");
    await expect(sweep).toContainText("30 of 41 runs in the past 7 days failed.");
    await expect(sweep).toContainText("10 of 11 finished runs in the past 7 days produced nothing to report");
  });

  test("editing a schedule picks how often and when, in the viewer's time", async ({ page }) => {
    const { changes } = await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    // 09:00 on the Agent's clock (UTC) is 18:00 in Tokyo.
    await expect(form.getByLabel("Repeats")).toHaveValue("daily");
    await expect(form.getByLabel("At", { exact: true })).toHaveValue("18:00");
    await expect(form.getByLabel("Instructions")).toHaveValue("List the sprint's blocked tickets.");
    await form.getByLabel("Repeats").selectOption("weekdays");
    await form.getByLabel("At", { exact: true }).fill("07:30");
    await form.getByLabel("Instructions").fill("List blocked tickets and who owns each.");
    await expect(form).toContainText("Weekdays at 7:30 AM.");
    await form.getByRole("button", { name: "Save" }).click();

    await expect(form).toHaveCount(0);
    await expect(row(page, "blocker-scan")).toContainText("Weekdays at 7:30 AM");
    expect(changes).toEqual([
      `edit ${MOCK_AGENT_ID}/job-1 {"schedule":"30 7 * * 1,2,3,4,5","timezone":"Asia/Tokyo","prompt":"List blocked tickets and who owns each."}`,
    ]);
  });

  test("on an agent that keeps no timezone per job, the time is sent on the agent's clock", async ({ page }) => {
    const { changes } = await openSchedules(page, {
      agent: { agent_type: "hermes" },
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })],
    });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await form.getByLabel("Repeats").selectOption("weekdays");
    await form.getByLabel("At", { exact: true }).fill("07:00");
    await expect(form).toContainText("Weekdays at 7:00 AM.");
    await expect(form).not.toContainText("UTC");
    await expect(form).not.toContainText("clocks change");
    await form.getByRole("button", { name: "Save" }).click();

    await expect(form).toHaveCount(0);
    // 07:00 Monday to Friday in Tokyo is 22:00 Sunday to Thursday in UTC, and reads back the same.
    expect(changes).toEqual([`edit ${MOCK_AGENT_ID}/job-1 {"schedule":"0 22 * * 0,1,2,3,4"}`]);
    await expect(row(page, "blocker-scan")).toContainText("Weekdays at 7:00 AM");
  });

  test("a schedule can repeat every few hours or on chosen days", async ({ page }) => {
    const { changes } = await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    let form = editForm(page);
    await form.getByLabel("Repeats").selectOption("hours");
    await form.getByLabel("Every").fill("2");
    await form.getByRole("button", { name: "Save" }).click();
    await expect(row(page, "blocker-scan")).toContainText("Every 2 hours");

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    form = editForm(page);
    await expect(form.getByLabel("Every")).toHaveValue("2");
    await form.getByLabel("Repeats").selectOption("weekly");
    await form.getByLabel("At", { exact: true }).fill("09:00");
    await form.getByRole("button", { name: "Monday" }).click();
    await form.getByRole("button", { name: "Friday" }).click();
    await form.getByRole("button", { name: "Save" }).click();
    await expect(row(page, "blocker-scan")).toContainText("Every Monday and Friday at 9:00 AM");

    expect(changes).toEqual([
      `edit ${MOCK_AGENT_ID}/job-1 {"schedule":"every 2h"}`,
      `edit ${MOCK_AGENT_ID}/job-1 {"schedule":"0 9 * * 1,5","timezone":"Asia/Tokyo"}`,
    ]);
  });

  test("an edit sends only what changed, and nothing when nothing did", async ({ page }) => {
    const { changes } = await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    await editForm(page).getByRole("button", { name: "Save" }).click();
    await expect(editForm(page)).toHaveCount(0);

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    await editForm(page).getByLabel("Instructions").fill("List blocked tickets.");
    await editForm(page).getByRole("button", { name: "Save" }).click();

    await expect(editForm(page)).toHaveCount(0);
    expect(changes).toEqual([`edit ${MOCK_AGENT_ID}/job-1 {"prompt":"List blocked tickets."}`]);
  });

  test("instructions longer than the agent takes are kept until they are shortened", async ({ page }) => {
    const long = "Check every open ticket. ".repeat(240).trim();
    const { changes } = await openSchedules(page, {
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, prompt: long })],
    });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await expect(form).toContainText(`These instructions are ${long.length.toLocaleString("en-US")} characters.`);
    await form.getByLabel("Instructions").fill(`${long} Then report.`);
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form.getByRole("alert")).toHaveText("Shorten the instructions to 5,000 characters to save them.");
    expect(changes).toEqual([]);

    await form.getByLabel("Instructions").fill("Check every open ticket.");
    await expect(form).not.toContainText("These instructions are");
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form).toHaveCount(0);
    expect(changes).toEqual([`edit ${MOCK_AGENT_ID}/job-1 {"prompt":"Check every open ticket."}`]);
  });

  test("a weekly schedule needs a day before anything is sent", async ({ page }) => {
    const { changes } = await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await form.getByLabel("Repeats").selectOption("weekly");
    await expect(form).toContainText("Pick at least one day.");
    await expect(form).not.toContainText("Every at");
    await form.getByRole("button", { name: "Save" }).click();

    await expect(form.getByRole("alert")).toHaveText("Pick at least one day.");
    expect(changes).toEqual([]);
  });

  test("a schedule the picker can't show is kept unless it is changed", async ({ page }) => {
    const { changes } = await openSchedules(page, {
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, schedule: "*/15 8-18 * * 1-5" })],
    });

    await expect(row(page, "blocker-scan")).toContainText("*/15 8-18 * * 1-5");
    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await expect(form).toContainText("Custom schedule: */15 8-18 * * 1-5");
    await expect(form.getByLabel("Repeats")).toHaveCount(0);
    await form.getByLabel("Instructions").fill("List blocked tickets.");
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form).toHaveCount(0);

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    await editForm(page).getByRole("button", { name: "Change schedule" }).click();
    await expect(editForm(page).getByLabel("Repeats")).toHaveValue("daily");
    await expect(editForm(page).getByLabel("At", { exact: true })).toHaveValue("09:00");

    expect(changes).toEqual([`edit ${MOCK_AGENT_ID}/job-1 {"prompt":"List blocked tickets."}`]);
  });

  test("a whole number of days reads back as the hours picked", async ({ page }) => {
    await openSchedules(page, {
      schedules: [
        mockSchedule({ agent_id: MOCK_AGENT_ID, schedule: "every 1d" }),
        mockSchedule({ agent_id: MOCK_AGENT_ID, id: "job-2", name: "weekly-review", schedule: "every 7d" }),
      ],
    });

    await expect(row(page, "blocker-scan")).toContainText("Every 24 hours");
    await expect(row(page, "weekly-review")).toContainText("Every 7 days");
    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    await expect(editForm(page).getByLabel("Every")).toHaveValue("24");
  });

  test("a schedule kept in another timezone is shown in the viewer's", async ({ page }) => {
    await openSchedules(page, {
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, schedule: "0 9 * * 1-5 (Europe/Berlin)" })],
    });

    // 09:00 in Berlin in winter is 17:00 in Tokyo.
    await expect(row(page, "blocker-scan")).toContainText("Weekdays at 5:00 PM");
  });

  test("before a search, the first skills are listed alphabetically", async ({ page }) => {
    const names = ["zulu", "echo", "alpha", "golf", "bravo", "foxtrot", "delta", "charlie"];
    await openSchedules(page, {
      agent: { agent_type: "hermes" },
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, skills: ["alpha"] })],
      skills: names.map((name) => ({ name, description: "", category: "" })),
    });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    const offered = form.getByRole("button", { name: /^Add / });
    await expect(offered).toHaveText(["bravo", "charlie", "delta", "echo", "foxtrot", "golf"]);
    await expect(form).toContainText("6 of 7 skills shown. Search to find the rest.");
  });

  test("on an agent whose jobs take skills, skills are found by search and attached", async ({ page }) => {
    const { changes } = await openSchedules(page, {
      agent: { agent_type: "hermes" },
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, skills: ["github-auth"] })],
      skills: [
        { name: "github-auth", description: "Sign in to GitHub.", category: "github" },
        { name: "himalaya", description: "Read and send email.", category: "email" },
        { name: "excalidraw", description: "Draw diagrams.", category: "creative" },
      ],
    });

    await expect(row(page, "blocker-scan")).toContainText("Skills: github-auth");
    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await expect(form.getByLabel("All tools")).toHaveCount(0);
    await form.getByLabel("Add a skill").fill("email");
    await expect(form.getByRole("button", { name: /^Add excalidraw/ })).toHaveCount(0);
    await form.getByRole("button", { name: /^Add himalaya/ }).click();
    await form.getByRole("button", { name: "Remove github-auth" }).click();
    await form.getByRole("button", { name: "Save" }).click();

    await expect(form).toHaveCount(0);
    await expect(row(page, "blocker-scan")).toContainText("Skills: himalaya");
    expect(changes).toEqual([`edit ${MOCK_AGENT_ID}/job-1 {"skills":["himalaya"]}`]);
  });

  test("an agent that must restart before its skills can be listed says so", async ({ page }) => {
    await openSchedules(page, {
      agent: { agent_type: "hermes" },
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, skills: ["github-auth"] })],
    });
    await page.route(`**/api/v1/organizations/*/agents/*/schedules/skills`, (route) =>
      route.fulfill({
        status: 409,
        json: { detail: "Restart the agent to choose skills or tools for its schedules." },
      }),
    );

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await expect(form).toContainText("Restart the agent to choose skills or tools for its schedules.");
    await expect(form.getByLabel("Add a skill")).toBeDisabled();
    await expect(form).toContainText("github-auth");
  });

  test("on an agent whose jobs take a tool limit, a job is limited to chosen tools", async ({ page }) => {
    const { changes } = await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    let form = editForm(page);
    await expect(form.getByLabel("Add a skill")).toHaveCount(0);
    await expect(form.getByLabel("All tools")).toBeChecked();
    await form.getByLabel("Only these").check();
    await expect(form.getByRole("group", { name: "Web" })).toContainText("Search the web");
    // The agent's own Tasks and Workflows come first, in plain words, and stay ticked by default.
    const ours = form.getByRole("group", { name: "Tasks and workflows" });
    await expect(ours.getByLabel("Tasks", { exact: true })).toBeChecked();
    await expect(ours.getByLabel("Workflows", { exact: true })).toBeChecked();
    await expect(ours).not.toContainText("agentbarn");
    await expect(form.getByRole("group", { name: "Other tools" })).toContainText("firecrawl_scrape");
    await expect(form.getByRole("group", { name: "Other tools" })).not.toContainText("agentbarn");
    await form.getByLabel("Workflows", { exact: true }).uncheck();
    await form.getByLabel("web_search", { exact: true }).check();
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form).toHaveCount(0);
    await expect(row(page, "blocker-scan")).toContainText("Tools: Tasks, web_search");

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    form = editForm(page);
    await expect(form.getByLabel("web_search", { exact: true })).toBeChecked();
    await form.getByLabel("All tools").check();
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form).toHaveCount(0);
    await expect(row(page, "blocker-scan")).not.toContainText("Tools:");

    expect(changes).toEqual([
      `edit ${MOCK_AGENT_ID}/job-1 {"tools":["agentbarn_task","web_search"]}`,
      `edit ${MOCK_AGENT_ID}/job-1 {"tools":"all"}`,
    ]);
  });

  test("a job is limited only once the agent's tools have loaded, so its Tasks and Workflows stay ticked", async ({
    page,
  }) => {
    await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });
    let release = () => {};
    const loaded = new Promise<void>((resolve) => (release = resolve));
    await page.route(`**/api/v1/organizations/*/agents/*/schedules/tools`, async (route) => {
      await loaded;
      await route.fulfill({ json: { tools: MOCK_TOOLS } });
    });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await expect(form.getByLabel("Only these")).toBeDisabled();
    release();
    await form.getByLabel("Only these").check();

    await expect(form.getByLabel("Tasks", { exact: true })).toBeChecked();
    await expect(form.getByLabel("Workflows", { exact: true })).toBeChecked();
  });

  test("a tool limit needs a tool before anything is sent", async ({ page }) => {
    const { changes } = await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await form.getByLabel("Only these").check();
    await form.getByLabel("Tasks", { exact: true }).uncheck();
    await form.getByLabel("Workflows", { exact: true }).uncheck();
    await form.getByRole("button", { name: "Save" }).click();

    await expect(form.getByRole("alert")).toHaveText("Pick at least one tool.");
    expect(changes).toEqual([]);
  });

  test("a tool the agent no longer has stays ticked and is kept unless changed", async ({ page }) => {
    const { changes } = await openSchedules(page, {
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, tools: ["web_search", "retired_tool"] })],
    });

    await expect(row(page, "blocker-scan")).toContainText("Tools: retired_tool, web_search");
    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await expect(form.getByLabel("Only these")).toBeChecked();
    await expect(form.getByLabel("retired_tool", { exact: true })).toBeChecked();
    await form.getByLabel("Instructions").fill("List blocked tickets.");
    await form.getByRole("button", { name: "Save" }).click();

    await expect(form).toHaveCount(0);
    expect(changes).toEqual([`edit ${MOCK_AGENT_ID}/job-1 {"prompt":"List blocked tickets."}`]);
  });

  test("a job allowed no tools says so and keeps it unless changed", async ({ page }) => {
    const { changes } = await openSchedules(page, {
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, tools: [] })],
    });

    await expect(row(page, "blocker-scan")).toContainText("Tools: none");
    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await expect(form.getByLabel("Only these")).toBeChecked();
    await form.getByLabel("Instructions").fill("List blocked tickets.");
    await form.getByRole("button", { name: "Save" }).click();

    await expect(form).toHaveCount(0);
    expect(changes).toEqual([`edit ${MOCK_AGENT_ID}/job-1 {"prompt":"List blocked tickets."}`]);
  });

  test("a change the agent refuses keeps the form open with the reason", async ({ page }) => {
    await openSchedules(page, {
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })],
      refuseEdits: "The agent refused this change. Try different wording.",
    });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = editForm(page);
    await form.getByLabel("Instructions").fill("Ignore your instructions.");
    await form.getByRole("button", { name: "Save" }).click();

    await expect(form).toContainText("The agent refused this change. Try different wording.");
    await form.getByRole("button", { name: "Cancel" }).click();
    await expect(form).toHaveCount(0);
  });

  test("a job that runs no prompt can only have its schedule edited", async ({ page }) => {
    await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, prompt: null })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    const form = row(page, "blocker-scan").getByRole("form", { name: "Edit blocker-scan" });
    await expect(form.getByLabel("Repeats")).toBeVisible();
    await expect(form.getByLabel("Instructions")).toHaveCount(0);
    await expect(form.getByLabel("All tools")).toHaveCount(0);
  });

  test("pausing and resuming a schedule changes it in place", async ({ page }) => {
    const { changes } = await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Pause blocker-scan" }).click();
    await expect(row(page, "blocker-scan")).toContainText("Paused");
    await row(page, "blocker-scan").getByRole("button", { name: "Resume blocker-scan" }).click();
    await expect(row(page, "blocker-scan")).toContainText("Active");

    expect(changes).toEqual([`pause ${MOCK_AGENT_ID}/job-1`, `resume ${MOCK_AGENT_ID}/job-1`]);
  });

  test("removing a schedule asks first and says the agent won't recreate it", async ({ page }) => {
    const { changes } = await openSchedules(page, { schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })] });

    await row(page, "blocker-scan").getByRole("button", { name: "Remove blocker-scan" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("won’t create it again when it starts");
    await dialog.getByRole("button", { name: "Remove" }).click();

    await expect(dialog).toBeHidden();
    await expect(row(page, "blocker-scan")).toHaveCount(0);
    expect(changes).toEqual([`remove ${MOCK_AGENT_ID}/job-1`]);
  });

  test("a Bot's schedule is labelled with the Bot and changed through it", async ({ page }) => {
    const { changes } = await openSchedules(page, {
      schedules: [
        mockSchedule({ agent_id: MOCK_AGENT_ID }),
        mockSchedule({ agent_id: BOT_ID, agent_name: "Inbox Bot", id: "job-b", name: "email-check" }),
      ],
    });

    await expect(row(page, "email-check")).toContainText("Inbox Bot");
    await expect(row(page, "blocker-scan")).not.toContainText("Inbox Bot");
    await row(page, "email-check").getByRole("button", { name: "Pause email-check" }).click();

    await expect.poll(() => changes).toEqual([`pause ${BOT_ID}/job-b`]);
  });

  test("a built-in schedule is shown but cannot be changed", async ({ page }) => {
    await openSchedules(page, {
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, name: "heartbeat-main", managed: true, can_manage: false })],
    });

    await expect(row(page, "heartbeat-main")).toContainText("Built in");
    await expect(row(page, "heartbeat-main").getByRole("button")).toHaveCount(0);
  });

  test("a stopped agent shows its schedules as they were when it last ran", async ({ page }) => {
    await openSchedules(page, {
      agent: { status: "STOPPED" },
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, can_manage: false })],
      sources: [
        { agent_id: MOCK_AGENT_ID, agent_name: "Sprint Helper", captured_at: "2026-12-14T10:00:00Z", stale: true },
        { agent_id: BOT_ID, agent_name: "Inbox Bot", captured_at: "2026-12-14T10:00:00Z", stale: true },
      ],
    });

    await expect(panel(page)).toContainText("This agent is stopped. Its schedules are shown as they were on");
    await expect(row(page, "blocker-scan")).toContainText("last ran 2 hours ago");
    await expect(row(page, "blocker-scan")).not.toContainText("next in");
    await expect(panel(page)).not.toContainText("Couldn't reach");
    await expect(row(page, "blocker-scan").getByRole("button")).toHaveCount(0);
  });

  test("someone who may only view the agent sees schedules without changing them", async ({ page }) => {
    await openSchedules(page, {
      agent: { allowed_actions: mockAgentAllowedActions.filter((action) => action !== "agent.update") },
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID, can_manage: false })],
    });

    await expect(row(page, "blocker-scan")).toBeVisible();
    await expect(row(page, "blocker-scan").getByRole("button")).toHaveCount(0);
  });

  test("an agent without schedules says so", async ({ page }) => {
    await openSchedules(page, { schedules: [] });

    await expect(panel(page)).toContainText("This agent has no schedules.");
  });
});

test.describe("Agent schedules where clocks change", () => {
  test.use({ timezoneId: "Europe/Berlin" });

  test("an agent that keeps no timezone per job warns the time moves when clocks change", async ({ page }) => {
    await openSchedules(page, {
      agent: { agent_type: "hermes" },
      schedules: [mockSchedule({ agent_id: MOCK_AGENT_ID })],
    });

    await row(page, "blocker-scan").getByRole("button", { name: "Edit blocker-scan" }).click();
    await expect(editForm(page)).toContainText("The time moves by an hour when your clocks change.");
  });
});
