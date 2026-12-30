import { expect, test } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { WORKFLOW_ID } from "../fixtures/workflows";
import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID, mockAgent } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { WorkflowDataSupport } from "../pages/data-support/workflow-data-support.po";
import { RUN_ID, WorkflowRunDataSupport } from "../pages/data-support/workflow-run-data-support.po";

const OTHER_ORG_ID = "99999999-9999-4999-8999-999999999999";
const PROPOSAL_ID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
const pages = `https://app.example.com/dashboard/${TEST_ORG_ID}/workflows`;

function agentSays(content: string, id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc") {
  return {
    id,
    direction: "OUTBOUND",
    content,
    occurred_at: "2026-11-24T10:00:00Z",
    delivery_status: "SUCCEEDED",
    cancel_requested_at: null,
    approval: null,
    error_message: null,
  };
}

/** A run the Agent proposed for the viewer, as the API reads it; nothing has started. */
function proposal(changes: Record<string, unknown> = {}) {
  return {
    id: PROPOSAL_ID,
    kind: "start_run",
    state: "PENDING",
    agent_id: MOCK_AGENT_ID,
    agent_name: "Sales Assistant",
    created_at: "2026-11-24T10:00:00Z",
    expires_at: "2026-11-24T10:30:00Z",
    decided_at: null,
    confirmed_in: null,
    workflow_id: WORKFLOW_ID,
    version_id: "11111111-1111-4111-8111-111111111111",
    version_number: 1,
    name: "Weekly pipeline report",
    title: "Week 12",
    inputs: [{ key: "period", label: "Period", type: "text", value: "This week" }],
    draft: null,
    run_id: null,
    page_path: `/dashboard/${TEST_ORG_ID}/workflows?workflowProposal=${PROPOSAL_ID}`,
    ...changes,
  };
}

test.describe("Web Chat workflow and run cards", () => {
  test.use({ storageState: { cookies: [], origins: [] } });
  let data: DataSupport;
  let runs: WorkflowRunDataSupport;

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.agents.interceptGetAgentRequest({ body: mockAgent });
    await data.agents.interceptGetAgentsRequest();
    await data.agents.interceptGetAgentTemplateRequest();
    await data.agents.interceptGetAgentHealthRequest();
    await data.agents.interceptGetConversationChannelsRequest();
    await data.agents.interceptGetTemplatesRequest();
    await data.agents.interceptGetAgentConfigurationRequest();
    await data.agents.interceptGetModelsRequest();
    await new WorkflowDataSupport(page).intercept(MOCK_AGENT_ID, { saved: true });
    runs = new WorkflowRunDataSupport(page);
    runs.approvalStep = true;
    runs.state = "AWAITING_APPROVAL";
    await runs.intercept(MOCK_AGENT_ID);
  });

  test("a run the Agent links to shows as a card with its live state and opens over the chat", async ({ page }) => {
    await data.agents.interceptWebChatHistory([
      agentSays(`Started it. Follow it here:\n\n${pages}?workflowRun=${RUN_ID}`),
    ]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    const card = page.getByRole("region", { name: "Workflow run: Weekly pipeline report" });
    await expect(card).toBeVisible();
    await expect(card.getByText("Waiting for a decision")).toBeVisible();
    await expect(card.getByText("Step 2 of 2: Review the draft")).toBeVisible();

    await card.getByRole("button", { name: "Open" }).click();
    const panel = page.getByRole("dialog");
    await expect(panel.getByLabel("Approval step", { exact: true })).toBeVisible();
    await expect(page).toHaveURL(/tab=chat/);
  });

  test("a workflow the Agent created shows as a card that opens its page", async ({ page }) => {
    await data.agents.interceptWebChatHistory([
      agentSays(`Created it: [Weekly pipeline report](${pages}?workflow=${WORKFLOW_ID})`),
    ]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    const card = page.getByRole("region", { name: "Workflow: Weekly pipeline report" });
    await expect(card.getByText(/Version 1 · \d+ steps/)).toBeVisible();
    await expect(card.getByRole("link", { name: "Open" })).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/workflows?workflow=${WORKFLOW_ID}`,
    );
  });

  test("links to another Organization, or runs the viewer cannot read, stay plain links", async ({ page }) => {
    runs.failRead = true;
    await data.agents.interceptWebChatHistory([
      agentSays(`https://app.example.com/dashboard/${OTHER_ORG_ID}/workflows?workflowRun=${RUN_ID}`),
      agentSays(`${pages}?workflowRun=${RUN_ID}`, "dddddddd-dddd-4ddd-8ddd-dddddddddddd"),
    ]);
    await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

    await expect(page.getByText(`${pages}?workflowRun=${RUN_ID}`)).toBeVisible();
    await expect(page.getByRole("region", { name: /^Workflow run:/ })).toHaveCount(0);
  });

  test.describe("a proposal the Agent made", () => {
    let decisions: string[];

    test.beforeEach(async ({ page }) => {
      decisions = [];
      let current = proposal();
      await page.route(`**/api/v1/organizations/*/workflow-proposals/${PROPOSAL_ID}**`, async (route) => {
        const action = route.request().url().split(PROPOSAL_ID)[1];
        if (route.request().method() === "POST") {
          decisions.push(action);
          current =
            action === "/confirm"
              ? proposal({
                  state: "CONFIRMED",
                  confirmed_in: "web",
                  run_id: RUN_ID,
                  decided_at: "2026-11-24T10:01:00Z",
                })
              : proposal({ state: "CANCELLED", decided_at: "2026-11-24T10:01:00Z" });
        }
        await route.fulfill({ json: current });
      });
      await data.agents.interceptWebChatHistory([
        agentSays(
          `I'd like to start a run of **Weekly pipeline report**. Nothing happens until you confirm it on the card below.\n\n${pages}?workflowProposal=${PROPOSAL_ID}`,
        ),
      ]);
    });

    test("shows what would run, and confirming it turns it into the run's card", async ({ page }) => {
      await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

      const card = page.getByRole("region", { name: "Proposal: Run Weekly pipeline report: Week 12" });
      await expect(card.getByText("Waiting for you to confirm")).toBeVisible();
      await expect(card.getByText("This week")).toBeVisible();
      await expect(card.getByText("Sales Assistant proposed this. Nothing happens until you confirm.")).toBeVisible();

      await card.getByRole("button", { name: "Confirm and start" }).click();

      await expect.poll(() => decisions).toEqual(["/confirm"]);
      await expect(page.getByRole("region", { name: "Workflow run: Weekly pipeline report" })).toBeVisible();
      await expect(page.getByRole("region", { name: /^Proposal:/ })).toHaveCount(0);
    });

    test("shows one card when the Agent repeats the link Agent Barn posted", async ({ page }) => {
      const link = `${pages}?workflowProposal=${PROPOSAL_ID}`;
      await data.agents.interceptWebChatHistory([
        agentSays(`I'd like to start a run. Nothing happens until you confirm it on the card below.\n\n${link}`),
        agentSays(`I have proposed the run. Please confirm it: ${link}`, "dddddddd-dddd-4ddd-8ddd-dddddddddddd"),
      ]);
      await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

      const cards = page.getByRole("region", { name: /^Proposal:/ });
      await expect(cards.first()).toBeVisible();
      await expect(page.getByText("I have proposed the run.")).toBeVisible();
      await expect(page.getByRole("link", { name: link })).toHaveCount(2);
      await expect(cards).toHaveCount(1);

      await cards.getByRole("button", { name: "Confirm and start" }).click();

      await expect.poll(() => decisions).toEqual(["/confirm"]);
      await expect(page.getByRole("region", { name: "Workflow run: Weekly pipeline report" })).toHaveCount(1);
    });

    test("cancelling it starts nothing and leaves no buttons", async ({ page }) => {
      await new AgentDetailPage(page).gotoChat(MOCK_AGENT_ID);

      const card = page.getByRole("region", { name: /^Proposal:/ });
      await card.getByRole("button", { name: "Cancel" }).click();

      await expect.poll(() => decisions).toEqual(["/cancel"]);
      await expect(card.getByText("Cancelled")).toBeVisible();
      await expect(card.getByRole("button")).toHaveCount(0);
    });

    test("its link from Slack opens it on the Workflows page to confirm there", async ({ page }) => {
      await page.goto(`/dashboard/${TEST_ORG_ID}/workflows?workflowProposal=${PROPOSAL_ID}`);

      const dialog = page.getByRole("dialog", { name: "Run Weekly pipeline report: Week 12" });
      await expect(dialog.getByText("Sales Assistant proposed this in chat for you.")).toBeVisible();
      await dialog.getByRole("button", { name: "Confirm and start" }).click();

      await expect.poll(() => decisions).toEqual(["/confirm"]);
      await expect(dialog.getByText("Confirmed")).toBeVisible();
      await dialog.getByRole("button", { name: "Open run" }).click();
      await expect(page).toHaveURL(new RegExp(`workflowRun=${RUN_ID}`));
      await expect(page).not.toHaveURL(/workflowProposal=/);
    });
  });
});
