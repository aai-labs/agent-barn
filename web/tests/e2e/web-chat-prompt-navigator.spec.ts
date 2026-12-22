import { expect, test } from "@playwright/test";

import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { MOCK_AGENT_ID, mockAgent } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const QUESTIONS = [
  "How should we plan the spring launch?",
  "Which channels reached the most customers last quarter?",
  "Draft   a short\n\nnote for the sales team",
  "What budget do we need for the trade fair?",
];
const FILE_NAMES = ["pipeline.csv", "forecast.xlsx"];
const LONG_REPLY = Array.from(
  { length: 10 },
  (_, index) => `Point ${index + 1}: ${"Here is more detail. ".repeat(12)}`,
).join("\n\n");

function messageId(index: number) {
  return `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
}

function message(index: number, direction: "INBOUND" | "OUTBOUND", content: string, attachments: unknown[] = []) {
  return {
    id: messageId(index),
    direction,
    content,
    occurred_at: `2026-12-07T10:${String(index).padStart(2, "0")}:00Z`,
    delivery_status: "SUCCEEDED",
    cancel_requested_at: null,
    approval: null,
    error_message: null,
    attachments,
  };
}

function conversation(questions: string[], reply = LONG_REPLY) {
  return questions.flatMap((question, index) => [
    message(index * 2 + 1, "INBOUND", question),
    message(index * 2 + 2, "OUTBOUND", reply),
  ]);
}

test.describe("Web Chat prompt navigator", () => {
  test.use({ storageState: { cookies: [], origins: [] } });
  let data: DataSupport;
  let agentPage: AgentDetailPage;

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    agentPage = new AgentDetailPage(page);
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
  });

  test("shows one tick per sent message, previews it on hover and jumps to it", async ({ page }) => {
    await data.agents.interceptWebChatHistory(conversation(QUESTIONS));
    await agentPage.gotoChat(MOCK_AGENT_ID);

    await expect(agentPage.promptNavigator().getByRole("button")).toHaveCount(QUESTIONS.length);
    await expect(agentPage.promptTick("Draft a short note for the sales team")).toBeVisible();

    await agentPage.promptTick(QUESTIONS[1]).hover();
    await expect(page.getByRole("tooltip")).toHaveText(QUESTIONS[1]);

    await agentPage.goToPrompt(QUESTIONS[1]);
    await expect(agentPage.chatMessage(QUESTIONS[1])).toBeInViewport();
    await expect(agentPage.promptTick(QUESTIONS[1])).toHaveAttribute("aria-current", "true");
    await expect(agentPage.promptNavigator().locator('button[tabindex="0"]')).toHaveCount(1);
  });

  test("the chosen message stays current when the next one is also near the top", async () => {
    await data.agents.interceptWebChatHistory(conversation(QUESTIONS, "Sure."));
    await agentPage.gotoChat(MOCK_AGENT_ID);

    await agentPage.goToPrompt(QUESTIONS[1]);
    await expect(agentPage.promptTick(QUESTIONS[1])).toHaveAttribute("aria-current", "true");
    await expect(agentPage.promptNavigator().locator('[aria-current="true"]')).toHaveCount(1);
  });

  test("arrow keys move between ticks", async () => {
    await data.agents.interceptWebChatHistory(conversation(QUESTIONS));
    await agentPage.gotoChat(MOCK_AGENT_ID);

    await agentPage.promptTick(QUESTIONS[0]).focus();
    await agentPage.promptTick(QUESTIONS[0]).press("ArrowDown");
    await expect(agentPage.promptTick(QUESTIONS[1])).toBeFocused();
    await agentPage.promptTick(QUESTIONS[1]).press("End");
    await expect(agentPage.promptTick(QUESTIONS[3])).toBeFocused();
    await agentPage.promptTick(QUESTIONS[3]).press("ArrowUp");
    await expect(agentPage.promptTick("Draft a short note for the sales team")).toBeFocused();
  });

  test("a message with only files is listed by its file names", async () => {
    const files = FILE_NAMES.map((filename, index) => ({
      id: messageId(90 + index),
      filename,
      content_type: "application/octet-stream",
      size: 1024,
      available: true,
    }));
    await data.agents.interceptWebChatHistory([
      ...conversation(QUESTIONS.slice(0, 1)),
      message(3, "INBOUND", "", files),
      message(4, "OUTBOUND", LONG_REPLY),
    ]);
    await agentPage.gotoChat(MOCK_AGENT_ID);

    await expect(agentPage.promptTick(FILE_NAMES.join(", "))).toBeVisible();
  });

  test("a chat with one sent message has no navigator", async () => {
    await data.agents.interceptWebChatHistory(conversation(QUESTIONS.slice(0, 1)));
    await agentPage.gotoChat(MOCK_AGENT_ID);

    await expect(agentPage.chatMessage(QUESTIONS[0])).toBeVisible();
    await expect(agentPage.promptNavigator()).toHaveCount(0);
  });
});
