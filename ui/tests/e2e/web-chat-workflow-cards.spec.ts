import { expect, test } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { WORKFLOW_ID } from "../fixtures/workflows";
import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID, mockAgent } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { WorkflowDataSupport } from "../pages/data-support/workflow-data-support.po";
import { RUN_ID, WorkflowRunDataSupport } from "../pages/data-support/workflow-run-data-support.po";

const OTHER_ORG_ID = "99999999-9999-4999-8999-999999999999";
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

  test("a run the Agent links to shows as a card with its live state and opens over the chat", async ({
    page,
  }) => {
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
});
