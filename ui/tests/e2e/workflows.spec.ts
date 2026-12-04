import { expect, test } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { WORKFLOW_ID, workflowDraft } from "../fixtures/workflows";
import { WorkflowsPage } from "../pages/workflows-page.po";
import {
  MOCK_AGENT_ID,
  mockAgent,
} from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { WorkflowDataSupport } from "../pages/data-support/workflow-data-support.po";

const NAME = workflowDraft.name;
const SLACK_WORKSPACE = {
  team_id: "T0APPROVE",
  name: "Acme Slack",
  connections: [
    {
      agent_id: MOCK_AGENT_ID,
      agent_name: "Maya",
      connection_id: "c0c0c0c0-0000-4000-8000-000000000001",
    },
  ],
};
type SavedDraft = {
  name: string;
  steps: { name: string; goal: string; artifact_description: string | null }[];
  inputs: { key: string; label: string; description: string; type: string }[];
};
const draftOf = (request: Record<string, unknown>) => request.draft as SavedDraft;

test.describe("WF01 Organization workflow authoring", () => {
  test.use({ storageState: { cookies: [], origins: [] } });
  let support: WorkflowDataSupport;
  test.beforeEach(async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.agents.interceptGetAgentRequest({ body: mockAgent });
    await data.agents.interceptGetAgentsRequest();
    support = new WorkflowDataSupport(page);
    await support.intercept(MOCK_AGENT_ID);
  });

  test("Workflows is an Organization destination and the Agent keeps only its runs", async ({
    page,
  }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=workflows`);
    await expect(workflows.sectionLink("Workflows")).toHaveAttribute("aria-current", "page");
    // Workflows are created and edited for the Organization, never on an Agent's page.
    await expect(page.getByRole("button", { name: "New workflow" })).toHaveCount(0);
    await expect(page.getByRole("tab", { name: "Workflows" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Run a workflow" })).toHaveAttribute(
      "href",
      new RegExp(`/dashboard/${TEST_ORG_ID}/workflows\\?.*agent=${MOCK_AGENT_ID}`),
    );
    await workflows.railLink().click();
    await expect(page).toHaveURL(new RegExp(`/dashboard/${TEST_ORG_ID}/workflows`));
    await expect(page.getByRole("heading", { name: "Workflows", level: 1 })).toBeVisible();
    await page.getByRole("tab", { name: "Workflows", exact: true }).click();
    await expect(workflows.card(NAME)).toBeVisible();
  });

  test("an old link to an Agent's saved workflow opens it for the Organization", async ({
    page,
  }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    await page.goto(
      `/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/workflows?workflow=${WORKFLOW_ID}`,
    );
    await expect(page).toHaveURL(
      new RegExp(`/dashboard/${TEST_ORG_ID}/workflows\\?workflow=${WORKFLOW_ID}`),
    );
    await expect(page.getByRole("heading", { name: NAME })).toBeVisible();
  });

  test("many Agents collapse past four pills into a searchable list", async ({ page }) => {
    const team = Array.from({ length: 9 }, (_, i) => ({
      ...mockAgent,
      id: `00000000-0000-4000-8000-0000000000${String(i + 10)}`,
      name: `Agent ${String.fromCharCode(65 + i)}`,
    }));
    await new DataSupport(page).agents.interceptGetAgentsRequest({
      body: { page: 1, page_size: 50, total: team.length, items: team },
    });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Summarize weekly pipeline changes");
    const pills = workflows.editor().getByRole("radiogroup", { name: /Default agent/ });
    await expect(pills.getByRole("radio")).toHaveCount(5);
    for (const name of ["No default", "Agent A", "Agent B", "Agent C", "Agent D"])
      await expect(workflows.defaultAgent(name)).toBeVisible();
    await expect(pills.getByRole("radio", { name: "Agent E" })).toHaveCount(0);
    await workflows.editor().getByRole("button", { name: "Choose from all 9 agents" }).click();
    await page.getByPlaceholder("Search agents…").fill("agent h");
    await expect(page.getByRole("option")).toHaveCount(1);
    await page.getByRole("option", { name: "Agent H" }).click();
    // The chosen Agent gets its own pill, and the overflow shrinks by one.
    await expect(workflows.defaultAgent("Agent H")).toBeChecked();
    await expect(pills.getByRole("radio")).toHaveCount(6);
    await expect(workflows.editor().getByRole("button", { name: /^Choose from all/ })).toHaveText(
      "4 more",
    );
    await workflows.buildExample();
    await workflows.save();
    expect(support.saveRequests[0]).toMatchObject({ default_agent_id: team[7].id });
  });

  test("a Bot can be the default Agent, named and placed after its Parent Agent", async ({ page }) => {
    const botId = "0000000b-0000-4000-8000-00000000000b";
    await new DataSupport(page).agents.interceptGetAgentsRequest({
      body: {
        page: 1,
        page_size: 100,
        total: 3,
        items: [
          mockAgent,
          { ...mockAgent, id: "77777777-7777-4777-8777-777777777777", name: "Rex" },
          { ...mockAgent, id: botId, name: "Scout", parent_agent_id: MOCK_AGENT_ID },
        ],
      },
    });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Summarize weekly pipeline changes");
    const pills = workflows.editor().getByRole("radiogroup", { name: /Default agent/ });
    await expect(pills.getByRole("radio").nth(2)).toHaveAccessibleName("Scout · Maya");
    await workflows.defaultAgent("Scout · Maya").click();
    await workflows.buildExample();
    await workflows.save();
    expect(support.saveRequests[0]).toMatchObject({ default_agent_id: botId });
  });

  test("create a workflow from the Organization page with a default Agent", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Summarize weekly pipeline changes");
    await expect(workflows.editor()).toContainText("New workflow");
    await workflows.buildExample();
    // A step is what the Agent does and produces: no separate output field, no step type.
    await expect(workflows.editor().getByText(/Output from this step/)).toHaveCount(0);
    await expect(workflows.step(1).getByRole("combobox")).toHaveCount(0);
    await expect(workflows.defaultAgent("No default")).toBeChecked();
    await workflows.defaultAgent("Maya").click();
    await workflows.save();
    await expect(page.getByText("Saved v1", { exact: false }).first()).toBeVisible();
    await expect(page.getByRole("heading", { name: NAME })).toBeVisible();
    expect(support.savePaths[0]).toMatch(new RegExp(`/organizations/${TEST_ORG_ID}/workflows$`));
    expect(support.saveRequests[0]).toMatchObject({ default_agent_id: MOCK_AGENT_ID });
    const draft = draftOf(support.saveRequests[0]);
    // Each step's name follows its prompt; the editor has no separate name field.
    expect(draft.steps.map((step) => step.name)).toEqual([
      "Read this week's pipeline",
      "Summarize changes and risks",
    ]);
    await expect(workflows.editor().getByLabel(/^Step \d+ name$/)).toHaveCount(0);
    expect(draft.steps.every((step) => step.artifact_description === null)).toBe(true);
    await workflows.backToList();
    await expect(workflows.card(NAME)).toBeVisible();
  });

  test("reorder, confirm removal and save an immutable plan", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Summarize weekly pipeline changes");
    await workflows.buildExample();
    await workflows.step(1).getByRole("button", { name: "Move step 1 down" }).click();
    await expect(workflows.stepInstructions(1)).toHaveValue("Summarize changes and risks");
    // A step with a prompt asks first; cancelling keeps it.
    await workflows.step(2).getByRole("button", { name: "Remove step 2" }).click();
    const confirm = page.getByRole("dialog", { name: "Remove step 2?" });
    await confirm.getByRole("button", { name: "Cancel" }).click();
    await expect(confirm).toHaveCount(0);
    await expect(workflows.stepInstructions(2)).toHaveValue("Read this week's pipeline");
    await workflows.addStep();
    await workflows.addStep();
    await workflows.stepInstructions(3).fill("Drop this step");
    await workflows.step(3).getByRole("button", { name: "Remove step 3" }).click();
    await page
      .getByRole("dialog", { name: "Remove step 3?" })
      .getByRole("button", { name: "Remove step" })
      .click();
    // An empty step goes at once, without asking.
    await workflows.step(3).getByRole("button", { name: "Remove step 3" }).click();
    await expect(page.getByRole("dialog", { name: /^Remove step/ })).toHaveCount(0);
    await expect(workflows.step(3)).toHaveCount(0);
    await expect(workflows.editor()).not.toContainText("Undo removal");
    await workflows.addStep();
    await workflows.stepInstructions(3).fill("Review the report for clarity");
    await workflows.save();
    await expect(page.getByText("Saved v1", { exact: false }).first()).toBeVisible();
    expect(support.saveRequests).toHaveLength(1);
    expect(draftOf(support.saveRequests[0]).steps.map((step) => step.name)).toEqual([
      "Summarize changes and risks",
      "Read this week's pipeline",
      "Review the report for clarity",
    ]);
  });

  test("a step is only its prompt; its saved name is the prompt's first line, shortened", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("A report");
    await workflows.name().fill("Prompt-only plan");
    await workflows.stepInstructions(1).fill("Check   the folder\nthen report what you found");
    await workflows.addStep();
    const long = `Review ${"every open pull request ".repeat(6)}and summarize`;
    await workflows.stepInstructions(2).fill(long);
    await workflows.addStep();
    // An emoji is two UTF-16 units; the cut lands after it, never inside it.
    await workflows.stepInstructions(3).fill(`${"x".repeat(78)}😀 and the rest of a long line`);
    await workflows.save();
    await expect(page.getByText("Saved v1", { exact: false }).first()).toBeVisible();
    const [first, second, third] = draftOf(support.saveRequests[0]).steps;
    expect(third.name).toBe(`${"x".repeat(78)}😀…`);
    expect(first.name).toBe("Check the folder");
    expect(first.goal).toBe("Check   the folder\nthen report what you found");
    expect(second.name.length).toBeLessThanOrEqual(80);
    expect(second.name).toMatch(/^Review every open pull request .*request…$/);
  });

  test("an approval step follows an agent step and saves with its type", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Prepare a report");
    await workflows.buildExample();
    const addApproval = workflows.editor().getByRole("button", { name: "Add approval step" });
    await addApproval.click();
    const steps = workflowDraft.steps.length;
    // An approval step reviews the agent step before it, so another can't follow straight away.
    await expect(addApproval).toBeDisabled();
    await expect(
      workflows.editor().getByRole("listitem", { name: `Step ${steps + 1} · Approval step` }),
    ).toBeVisible();
    await workflows.editor()
      .getByLabel(`Step ${steps + 1} approval instructions`)
      .fill("Check the totals\nand the tone");
    await expect(workflows.editor().getByText("Add step:", { exact: true })).toBeVisible();
    const decisions = workflows.editor().getByRole("group", {
      name: `Step ${steps + 1} allowed decisions`,
    });
    // Every decision is offered by default, and Approve can't be turned off.
    await expect(decisions.getByRole("button", { name: "Approve" })).toBeDisabled();
    await expect(decisions.getByRole("button", { name: "Approve" })).toHaveAttribute("aria-pressed", "true");
    await decisions.getByRole("button", { name: "Request changes" }).click();
    await expect(decisions.getByRole("button", { name: "Request changes" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    await workflows.save();
    await expect(page.getByText("Saved v1", { exact: false }).first()).toBeVisible();
    const saved = draftOf(support.saveRequests[0]).steps as unknown as {
      type: string;
      name: string;
      goal: string;
      allowed_decisions?: string[] | null;
    }[];
    expect(saved.map((step) => step.type)).toEqual([
      ...workflowDraft.steps.map(() => "agent"),
      "approval",
    ]);
    expect(saved.at(-1)).toMatchObject({
      name: "Check the totals",
      goal: "Check the totals\nand the tone",
      allowed_decisions: ["approve", "reject"],
    });
    expect(saved[0].allowed_decisions ?? null).toBeNull();
  });

  test("an approval step can't come first", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Prepare a report");
    await workflows.buildExample();
    await workflows.editor().getByRole("button", { name: "Add approval step" }).click();
    const last = workflowDraft.steps.length + 1;
    await workflows.editor().getByLabel(`Step ${last} approval instructions`).fill("Check it");
    for (let index = last; index > 1; index--)
      await workflows.editor().getByRole("button", { name: `Move step ${index} up` }).click();
    await workflows.save();
    await expect(
      workflows.editor().getByText("An approval step can't come first; it reviews the agent step before it").first(),
    ).toBeVisible();
    expect(support.saveRequests).toHaveLength(0);
  });

  test("removing every step disables saving until one is added", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("A report");
    await workflows.name().fill("Solo plan");
    await workflows.stepInstructions(1).fill("Only step");
    await workflows.step(1).getByRole("button", { name: "Remove step 1" }).click();
    await page
      .getByRole("dialog", { name: "Remove step 1?" })
      .getByRole("button", { name: "Remove step" })
      .click();
    await expect(workflows.saveButton()).toBeDisabled();
    await expect(workflows.editor()).toContainText("needs at least one step");
    await workflows.addStep();
    await workflows.stepInstructions(1).fill("Only step");
    await expect(workflows.saveButton()).toBeEnabled();
  });

  test("cards show the plan, its default Agent and the runs the viewer can see", async ({ page }) => {
    support.defaultAgentId = MOCK_AGENT_ID;
    support.runCount = 12;
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    const card = workflows.card(NAME);
    await expect(card).toContainText("v1");
    await expect(card).toContainText("Summarize weekly pipeline changes");
    await expect(card).toContainText("Maya");
    await expect(card).toContainText("12 runs");
    await expect(card).not.toContainText("Created by");
    await expect(card.getByRole("button", { name: `Run ${NAME}` })).toHaveText("Run");
    await card.getByRole("button", { name: `Actions for ${NAME}` }).click();
    await expect(page.getByRole("menuitem")).toHaveText([
      "Edit",
      "Duplicate",
      "Open latest run",
      "Archive",
    ]);
    // Rows keep their label on one line rather than wrapping to the trigger's width.
    const latest = await page.getByRole("menuitem", { name: "Open latest run" }).boundingBox();
    const edit = await page.getByRole("menuitem", { name: "Edit" }).boundingBox();
    expect(latest!.height).toBeLessThan(edit!.height * 1.25);
    await page.keyboard.press("Escape");
    await workflows.open(NAME);
    await expect(page.getByRole("heading", { name: NAME })).toBeVisible();
    await expect(page.getByText("Created by Dana Creator", { exact: false })).toBeVisible();
  });

  test("a card without a default Agent offers to assign one when run", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    const card = workflows.card(NAME);
    await expect(card).toContainText("Unassigned");
    await expect(card).toContainText("0 runs");
    await expect(card.getByRole("button", { name: `Run ${NAME}` })).toHaveText("Assign & run");
  });

  test("a Member who did not create a workflow can read, run and duplicate it, not change it", async ({
    page,
  }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true, viewer: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.card(NAME).getByRole("button", { name: `Actions for ${NAME}` }).click();
    await expect(page.getByRole("menuitem")).toHaveText(["Duplicate", "Open latest run"]);
    await page.keyboard.press("Escape");
    await workflows.open(NAME);
    await expect(page.getByRole("button", { name: "Edit workflow" })).toHaveCount(0);
    await workflows.history();
    await expect(page.getByRole("button", { name: "View v1" })).toBeVisible();
  });

  test("Duplicate opens a copy that saves as a new workflow", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true, viewer: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.cardAction(NAME, "Duplicate");
    await expect(workflows.editor()).toContainText("Duplicate workflow");
    await expect(workflows.name()).toHaveValue(`${NAME} (copy)`);
    await expect(workflows.stepInstructions(2)).toHaveValue("Summarize changes and risks");
    await workflows.save();
    expect(support.savePaths[0]).toMatch(/\/workflows$/);
    expect(draftOf(support.saveRequests[0]).name).toBe(`${NAME} (copy)`);
  });

  test("editing folds a step's earlier output text into what the Agent does", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await expect(workflows.editor()).toContainText("Refine the workflow");
    await expect(workflows.stepInstructions(1)).toHaveValue(
      "Read this week's pipeline\n\nOutput: Source data",
    );
    await expect(workflows.stepInstructions(2)).toHaveValue("Summarize changes and risks");
    await workflows.name().fill("Renamed report");
    await workflows.save();
    await expect(page.getByRole("heading", { name: "Renamed report" })).toBeVisible();
    await expect(page.getByText("Saved v2", { exact: false }).first()).toBeVisible();
    expect(support.savePaths[0]).toMatch(new RegExp(`/workflows/${WORKFLOW_ID}/versions$`));
    expect(support.saveRequests[0]).toMatchObject({ expected_revision: 1 });
    expect(draftOf(support.saveRequests[0]).steps[0]).toMatchObject({
      goal: "Read this week's pipeline\n\nOutput: Source data",
      artifact_description: null,
    });
    expect(support.updateRequests).toHaveLength(0);
  });

  test("changing only the default Agent saves no new version", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.defaultAgent("Maya").click();
    await workflows.save();
    await expect(workflows.editor()).toHaveCount(0);
    expect(support.saveRequests).toHaveLength(0);
    expect(support.updateRequests).toEqual([
      { expected_revision: 1, default_agent_id: MOCK_AGENT_ID },
    ]);
    await expect(page.getByText("Saved v1", { exact: false }).first()).toBeVisible();
    // The default is shown again when the editor reopens.
    await workflows.edit();
    await expect(workflows.defaultAgent("Maya")).toBeChecked();
    // Saving with nothing changed sends nothing.
    await workflows.save();
    await expect(workflows.editor()).toHaveCount(0);
    expect(support.updateRequests).toHaveLength(1);
    expect(support.saveRequests).toHaveLength(0);
  });

  test("approval requests are off until a Slack user is chosen, and save without a version", async ({
    page,
  }) => {
    support.slackWorkspaces = [SLACK_WORKSPACE];
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await expect(workflows.approvalRequests()).toHaveAttribute("aria-checked", "false");
    await workflows.approvalRequests().click();
    await expect(workflows.editor()).toContainText(
      "This Slack user must have an Agent Barn account with permission to update the Agent (agent.update). Otherwise they can open the link but cannot decide.",
    );
    // Turning it on without a user is refused before anything is sent.
    await workflows.save();
    await expect(workflows.editor()).toContainText("Choose the Slack user who receives approval requests");
    expect(support.updateRequests).toHaveLength(0);
    await workflows.chooseSlackUser("Aria");
    await expect(workflows.editor()).toContainText("Aria");
    await workflows.save();
    await expect(workflows.editor()).toHaveCount(0);
    expect(support.saveRequests).toHaveLength(0);
    expect(support.updateRequests).toEqual([
      {
        expected_revision: 1,
        approval_notice: {
          enabled: true,
          platform: "slack",
          recipient: "slack_user",
          slack_user_id: "user-one",
          slack_user_name: "Aria",
          slack_team_id: SLACK_WORKSPACE.team_id,
        },
      },
    ]);
    await workflows.edit();
    await expect(workflows.approvalRequests()).toHaveAttribute("aria-checked", "true");
    await expect(workflows.editor()).toContainText("Aria");
  });

  test("approval requests can go to whoever started the run, with no Slack user to choose", async ({
    page,
  }) => {
    support.slackWorkspaces = [SLACK_WORKSPACE];
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.approvalRequests().click();
    await workflows.recipient("The person who started the run");
    await expect(workflows.editor().getByRole("button", { name: "Choose Slack user" })).toHaveCount(0);
    await expect(workflows.editor()).toContainText("only if they have linked their Slack account");
    await workflows.save();
    await expect(workflows.editor()).toHaveCount(0);
    expect(support.updateRequests).toEqual([
      {
        expected_revision: 1,
        approval_notice: {
          enabled: true,
          platform: "slack",
          recipient: "run_initiator",
          slack_user_id: null,
          slack_user_name: null,
          slack_team_id: null,
        },
      },
    ]);
  });

  test("with Slack in several workspaces, the workspace is chosen before the user", async ({ page }) => {
    support.slackWorkspaces = [
      SLACK_WORKSPACE,
      { ...SLACK_WORKSPACE, team_id: "T0OTHER", name: "Globex Slack" },
    ];
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.approvalRequests().click();
    const choose = workflows.editor().getByRole("button", { name: "Choose Slack user" });
    await expect(choose).toBeDisabled();
    await expect(workflows.editor()).toContainText("Choose the workspace first.");
    await workflows.editor().getByRole("combobox", { name: "Slack workspace" }).click();
    await page.getByRole("option", { name: "Globex Slack" }).click();
    await workflows.chooseSlackUser("Aria");
    await workflows.save();
    await expect(workflows.editor()).toHaveCount(0);
    expect(support.updateRequests[0]).toMatchObject({
      approval_notice: { enabled: true, slack_user_id: "user-one", slack_team_id: "T0OTHER" },
    });
  });

  test("without Slack on an Agent the author can update, no one can be chosen", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.approvalRequests().click();
    await expect(workflows.editor()).toContainText("None of the agents you can update has Slack connected");
    await expect(workflows.editor().getByRole("button", { name: "Choose Slack user" })).toBeDisabled();
  });

  test("a changed plan and default Agent save a version, then the default", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.name().fill("Renamed report");
    await workflows.defaultAgent("Maya").click();
    await workflows.save();
    await expect(page.getByRole("heading", { name: "Renamed report" })).toBeVisible();
    expect(support.saveRequests).toHaveLength(1);
    expect(support.updateRequests).toEqual([
      { expected_revision: 2, default_agent_id: MOCK_AGENT_ID },
    ]);
  });

  test("an input is one description; its label and key follow it, and file inputs save", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Prepare a report");
    await workflows.buildExample();
    await expect(workflows.editor().getByLabel("Input 1 key")).toHaveCount(0);
    await expect(workflows.editor().getByLabel("Input 1 label")).toHaveCount(0);
    await workflows.editor().getByLabel("Input 1 description").fill("  Sales   Region  ");
    await workflows.useFileInput();
    await expect(
      workflows.editor().getByRole("radio", { name: "File", exact: true }),
    ).toHaveAttribute("aria-checked", "true");
    // Clicking the visible caption toggles the checkbox.
    await workflows.editor().getByText("Required", { exact: true }).click();
    await expect(workflows.editor().getByLabel("Input 1 required")).not.toBeChecked();
    await workflows.save();
    await expect(page.getByText("Saved v1", { exact: false }).first()).toBeVisible();
    expect(draftOf(support.saveRequests[0]).inputs[0]).toMatchObject({
      label: "Sales Region",
      key: "sales-region",
      type: "file",
      required: false,
    });
  });

  test("a description keeps its lines, and its label and key until the first line changes", async ({
    page,
  }) => {
    const saved = "Which topic to digest\nSecond line of help";
    await support.intercept(MOCK_AGENT_ID, { saved: true, inputDescription: saved });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.cardAction(NAME, "Edit");
    const description = workflows.editor().getByLabel("Input 1 description");
    await expect(description).toHaveValue(saved);
    await description.fill(`${saved}, and more`);
    await workflows.save();
    await expect.poll(() => support.saveRequests.length).toBe(1);
    expect(draftOf(support.saveRequests.at(-1)!).inputs[0]).toMatchObject({
      description: `${saved}, and more`,
      label: "Reporting period",
      key: "period",
    });
    await expect(workflows.editor()).toHaveCount(0);
    await workflows.cardAction(NAME, "Edit");
    await description.fill(`Topic to digest\nSecond line of help`);
    await workflows.save();
    await expect.poll(() => support.saveRequests.length).toBe(2);
    expect(draftOf(support.saveRequests.at(-1)!).inputs[0]).toMatchObject({
      label: "Topic to digest",
      key: "topic-to-digest",
    });
  });

  test("similar descriptions name the colliding input, and distinct ones save", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Prepare a report");
    await workflows.buildExample();
    await workflows.addInput();
    await workflows.editor().getByLabel("Input 2 description").fill("Period: to summarize!");
    await workflows.save();
    await expect(workflows.error()).toContainText(
      "Input 2 · Description: Matches input 1 once case, accents and punctuation are ignored",
    );
    await expect(workflows.editor().getByLabel("Input 2 description")).toHaveValue(
      "Period: to summarize!",
    );
    expect(support.saveRequests).toHaveLength(0);
    await workflows.editor().getByLabel("Input 2 description").fill("2nd owner's e-mail (Café)");
    await workflows.save();
    await expect(page.getByText("Saved v1", { exact: false }).first()).toBeVisible();
    expect(draftOf(support.saveRequests[0]).inputs.map((input) => input.key)).toEqual([
      "period-to-summarize",
      "input-2nd-owners-e-mail-cafe",
    ]);
  });

  test("long and non-Latin input descriptions retain short labels and distinct valid keys", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("Prepare a report");
    await workflows.buildExample();
    const descriptions = [
      `First${" word".repeat(40)}`,
      `Second${" word".repeat(40)}`,
      "客户名称",
      "客户地区",
    ];
    for (const [index, description] of descriptions.entries()) {
      if (index) await workflows.addInput();
      await workflows.editor().getByLabel(`Input ${index + 1} description`).fill(description);
    }
    await workflows.save();
    await expect(page.getByText("Saved v1", { exact: false }).first()).toBeVisible();
    const inputs = draftOf(support.saveRequests[0]).inputs;
    expect(inputs.map((input) => input.description)).toEqual(descriptions);
    expect(inputs[0].label).toMatch(/^First word .*word…$/);
    expect(inputs.every((input) => input.label.length <= 80)).toBe(true);
    expect(inputs.slice(2).map((input) => input.label)).toEqual(["客户名称", "客户地区"]);
    expect(new Set(inputs.map((input) => input.key)).size).toBe(descriptions.length);
    for (const input of inputs) expect(input.key).toMatch(/^[a-z][a-z0-9_-]{0,63}$/);
  });

  test("an empty new step asks for its prompt, never a name", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.addStep();
    await workflows.stepInstructions(3).focus();
    await workflows.name().focus();
    await expect(workflows.step(3)).toContainText("Enter a description");
    await workflows.save();
    await expect(workflows.step(3)).toContainText("Enter a description");
    await expect(workflows.editor()).not.toContainText("Enter a name");
  });

  test("fields explain problems once left, and save names every problem", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create();
    await workflows.name().focus();
    await workflows.purpose().focus();
    await expect(workflows.editor().getByText("Enter a name")).toBeVisible();
    expect(support.saveRequests).toHaveLength(0);
    await workflows.name().fill("Named plan");
    await workflows.save();
    await expect(workflows.error()).not.toContainText("Step 1 · Name");
    await expect(workflows.error()).toContainText(
      "Step 1 · What should the agent do?: Enter a description",
    );
    await expect(workflows.name()).toHaveValue("Named plan");
    expect(support.saveRequests).toHaveLength(0);
  });

  test("a retry after the version saved changes only the default Agent", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.name().fill("Renamed report");
    await workflows.defaultAgent("Maya").click();
    support.failUpdate = true;
    await workflows.save();
    await expect(workflows.error()).toContainText(
      "Version 2 was saved, but the default agent and approval requests were not changed.",
    );
    await workflows.save();
    await expect(workflows.editor()).toHaveCount(0);
    // One version, not a second identical one; the default goes out again on its revision.
    expect(support.saveRequests).toHaveLength(1);
    expect(support.updateRequests).toEqual([
      { expected_revision: 2, default_agent_id: MOCK_AGENT_ID },
      { expected_revision: 2, default_agent_id: MOCK_AGENT_ID },
    ]);
  });

  test("a failed read of the workflow keeps the open draft", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.name().fill("My edited report");
    // The refused save rereads the workflow, and that read fails.
    support.conflictSave = true;
    support.failDetail = true;
    await workflows.save();
    await expect(page.getByText("We couldn’t load this workflow")).toBeVisible();
    await expect(workflows.name()).toHaveValue("My edited report");
  });

  test("arrow keys move through an input's types and the default Agent pills", async ({ page }) => {
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("A report");
    await workflows.addInput();
    const types = workflows.editor().getByRole("radiogroup", { name: "Input 1 type" });
    await types.getByRole("radio", { name: "Text", exact: true }).focus();
    await page.keyboard.press("ArrowRight");
    await expect(types.getByRole("radio", { name: "File", exact: true })).toBeChecked();
    await expect(types.getByRole("radio", { name: "File", exact: true })).toBeFocused();
    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("ArrowLeft");
    await expect(types.getByRole("radio", { name: "Yes / no", exact: true })).toBeChecked();
    await workflows.defaultAgent("No default").focus();
    await page.keyboard.press("ArrowRight");
    await expect(workflows.defaultAgent("Maya")).toBeChecked();
  });

  test("validation and save conflicts retain edits and recover explicitly", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.name().fill("");
    await workflows.save();
    await expect(workflows.error()).toContainText("Enter a name");
    await workflows.name().fill("My edited report");
    support.conflictSave = true;
    support.conflictDescription = "Owner rewrote the outcome";
    await workflows.save();
    await expect(workflows.error()).toContainText("Workflow changed");
    await expect(workflows.name()).toHaveValue("My edited report");
    await workflows
      .editor()
      .getByRole("button", { name: "Load current revision and keep my edits" })
      .click();
    await expect(
      workflows.editor().getByRole("status").filter({ hasText: "Current revision loaded" }),
    ).toContainText("Owner rewrote the outcome");
    await expect(workflows.error()).toHaveCount(0);
    await workflows.save();
    await expect(page.getByRole("heading", { name: "My edited report" })).toBeVisible();
    expect(support.saveRequests.at(-1)?.expected_revision).toBe(2);
    await workflows.history();
    await page.getByRole("button", { name: "View v1" }).first().click();
    await expect(page.getByRole("heading", { name: NAME })).toBeVisible();
  });

  test("server validation errors use the form's labels and preserve the draft", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.name().fill("Renamed report");
    support.validationSaveErrors = [
      { loc: ["body", "draft", "steps", 1, "goal"], msg: "Clarify the goal" },
    ];
    await workflows.save();
    await expect(workflows.error()).toContainText(
      "Step 2 · What should the agent do?: Clarify the goal",
    );
    await expect(workflows.stepInstructions(2)).toHaveValue(workflowDraft.steps[1].goal);
    await workflows.stepInstructions(2).fill("All changes and risks are clearly summarized");
    await workflows.save();
    expect(support.saveRequests).toHaveLength(2);
    expect(support.saveRequests[1]).toMatchObject({
      draft: { inputs: [{ key: "period", label: "Reporting period" }] },
    });
  });

  test("losing save authority disables the form after the first refusal", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.name().fill("My edited report");
    support.forbidSave = true;
    support.saveAllowed = false;
    await workflows.save();
    await expect(workflows.error()).toBeVisible();
    await expect(workflows.saveButton()).toBeDisabled();
    await expect(workflows.name()).toHaveValue("My edited report");
    await expect(workflows.name()).toBeDisabled();
  });

  test("a failed capabilities refresh keeps the page and the draft", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.edit();
    await workflows.name().fill("My edited report");
    support.failCapabilities = true;
    support.conflictSave = true;
    await workflows.save();
    await expect(workflows.error()).toContainText("Workflow changed");
    await expect(workflows.name()).toHaveValue("My edited report");
    await expect(workflows.railLink()).toBeVisible();
  });

  test("closing a changed draft asks first, on a phone too", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.create("A report");
    await workflows.name().focus();
    await page.keyboard.type("Keyboard plan");
    await workflows.editor().getByRole("button", { name: "Cancel", exact: true }).click();
    const confirm = workflows.confirmation(/^Discard unsaved changes\?$/);
    await expect(confirm).toBeVisible();
    await confirm.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(workflows.name()).toHaveValue("Keyboard plan");
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    await workflows.editor().getByRole("button", { name: "Cancel", exact: true }).click();
    await confirm.getByRole("button", { name: "Discard changes" }).click();
    await expect(workflows.editor()).toHaveCount(0);
    expect(support.saveRequests).toHaveLength(0);
  });

  test("archived workflows are one toggle away and the choice survives reload", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await expect(workflows.card(NAME)).toBeVisible();
    await expect(page.getByText("1 workflow", { exact: true })).toBeVisible();
    expect(support.listQueries.at(-1)).toContain("archived=false");
    expect(support.listQueries.at(-1)).not.toContain("created_by_me");
    await workflows.toggleArchived();
    await expect(page.getByRole("heading", { name: "Nothing here" })).toBeVisible();
    expect(support.listQueries.at(-1)).toContain("archived=true");
    await page.reload();
    await expect(page.getByRole("button", { name: "Back to workflows" })).toBeVisible();
    await workflows.toggleArchived();
    await expect(workflows.card(NAME)).toBeVisible();
  });

  test("archive from a card moves the workflow to Archived and keeps its history", async ({
    page,
  }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await workflows.cardAction(NAME, "Archive");
    await workflows.confirmArchive();
    await expect(workflows.card(NAME)).toHaveCount(0);
    await workflows.toggleArchived();
    const card = workflows.card(NAME);
    await expect(card).toContainText("Archived");
    await expect(card.getByRole("button", { name: `Run ${NAME}` })).toBeDisabled();
    await workflows.open(NAME);
    await expect(page.getByText("Saved v1 · Archived", { exact: false })).toBeVisible();
    await expect(page.getByRole("button", { name: "Edit workflow" })).toHaveCount(0);
    await workflows.history();
    await expect(page.getByRole("button", { name: "View v1" })).toBeVisible();
  });

  test("archive from the workflow's own page removes authoring controls", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.archive();
    await workflows.confirmArchive();
    await expect(page.getByText("Saved v1 · Archived", { exact: false })).toBeVisible();
    await expect(page.getByRole("button", { name: "Edit workflow" })).toHaveCount(0);
  });

  test("reads only visible views and reuses the save response instead of rereading", async ({
    page,
  }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await expect(page.getByRole("heading", { name: NAME })).toBeVisible();
    expect(support.reads).toEqual({ list: 0, detail: 1, versions: 0 });
    await workflows.history();
    await expect(page.getByRole("button", { name: "View v1" })).toBeVisible();
    expect(support.reads.versions).toBe(1);
    await page.getByRole("tab", { name: "Overview" }).click();
    await workflows.edit();
    await workflows.name().fill("Renamed report");
    await workflows.save();
    await expect(page.getByRole("heading", { name: "Renamed report" })).toBeVisible();
    await expect(page.getByText("Saved v2", { exact: false }).first()).toBeVisible();
    expect(support.reads).toEqual({ list: 0, detail: 1, versions: 1 });
    await workflows.backToList();
    const card = workflows.card("Renamed report");
    await expect(card).toContainText("v2");
    expect(support.reads.list).toBe(1);
  });

  test("list pagination survives reload and returning from a workflow", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true, paginated: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await expect(workflows.card("Account briefs")).toBeVisible();
    await page.getByRole("button", { name: "Next", exact: true }).click();
    await expect(page).toHaveURL(/workflowPage=2/);
    await expect(workflows.card(NAME)).toBeVisible();
    await page.reload();
    await expect(page.getByText("Page 2", { exact: true })).toBeVisible();
    expect(support.readPages.list.at(-1)).toBe(2);
    await workflows.open(NAME);
    await expect(page.getByRole("heading", { name: NAME })).toBeVisible();
    await workflows.backToList();
    await expect(page.getByText("Page 2", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Previous", exact: true }).click();
    await expect(workflows.card("Account briefs")).toBeVisible();
    await expect(page).not.toHaveURL(/workflowPage=/);
  });

  test("history pagination survives reload and invalid page parameters use page one", async ({
    page,
  }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true, paginated: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await workflows.history();
    await page.getByRole("button", { name: "Next versions" }).click();
    await expect(page).toHaveURL(/workflowVersionPage=2/);
    await expect(page.getByRole("button", { name: "View v1" })).toBeVisible();
    await page.reload();
    await expect(page.getByText("Page 2", { exact: true })).toBeVisible();
    expect(support.readPages.versions.at(-1)).toBe(2);
    await page.goto(
      `/dashboard/${TEST_ORG_ID}/workflows?workflowPage=-2&workflowVersionPage=9007199254740992&workflow=${WORKFLOW_ID}`,
    );
    await workflows.history();
    await expect(page.getByText("Page 1", { exact: true })).toBeVisible();
    expect(support.readPages.versions.at(-1)).toBe(1);
  });

  test("lost access replaces protected workflow detail", async ({ page }) => {
    await support.intercept(MOCK_AGENT_ID, { saved: true });
    const workflows = new WorkflowsPage(page);
    await workflows.goto(TEST_ORG_ID, WORKFLOW_ID);
    await expect(page.getByRole("heading", { name: NAME })).toBeVisible();
    support.denyAccess = true;
    await page.reload();
    await expect(page.getByText("We couldn’t load this workflow", { exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: NAME })).toHaveCount(0);
  });

  test("in-app Organization switching drops drafts and cannot reuse cached definitions", async ({
    page,
  }) => {
    const otherId = "99999999-9999-4999-8999-999999999999";
    await support.enableOrganizationSwitch(otherId);
    await support.intercept(MOCK_AGENT_ID, { saved: true, organizationId: TEST_ORG_ID });
    await new WorkflowDataSupport(page).intercept(MOCK_AGENT_ID, {
      saved: false,
      organizationId: otherId,
    });
    const workflows = new WorkflowsPage(page);
    await workflows.goto();
    await expect(workflows.card(NAME)).toBeVisible();
    await workflows.switchOrganization("Globex");
    await expect(page).toHaveURL(new RegExp(`/dashboard/${otherId}`));
    // In-app, so the query cache stays: the other Organization must not see these.
    await workflows.railLink().click();
    await page.getByRole("tab", { name: "Workflows", exact: true }).click();
    await expect(page.getByRole("heading", { name: "No workflows yet" })).toBeVisible();
    await expect(workflows.card(NAME)).toHaveCount(0);
  });
});
