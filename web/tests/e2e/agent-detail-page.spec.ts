import { expect, test, type Locator, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import {
  COMMUNICATION_CONNECTION_ID,
  COMMUNICATION_DELIVERY_ID,
  mockCommunicationConnection,
  mockCommunicationPlatforms,
  mockDeadLetteredCommunicationDeliveryJournalPage,
  SAFE_ERROR_DETAILS,
  SAFE_PROVIDER_ERROR,
} from "../fixtures/communication-connections";
import {
  MOCK_AGENT_ID,
  MOCK_ORG_ID,
  mockAgent,
  mockAgentAllowedActions,
  mockAgentConfiguration,
  mockAgentTemplate,
  mockAssignedSkill,
  mockSecret,
  mockTemplates,
  mockToolCall,
  mockWebChatApprovalPrompt,
  mockVersionsForKey,
} from "../pages/data-support/agent-data-support.po";
import {
  mockCustomSkill,
  mockPlatformSkill,
  MOCK_PLATFORM_SKILL_ID,
} from "../pages/data-support/skill-data-support.po";
import { agentCost, costRecord } from "../pages/data-support/cost-data-support.po";
import { ArtifactDataSupport } from "../pages/data-support/artifact-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { AgentDetailPage } from "../pages/agent-detail-page.po";
import { CommunicationConnectionDetailPage } from "../pages/communication-connection-detail-page.po";

test.describe("Agent Detail Page", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest();
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetAgentHealthRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
  });

  test("should load agent detail page on its Overview, with Chat a section away", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await expect(agentDetailPage.agentName("Maya")).toBeVisible();
    await expect(page.getByTestId("agent-about-overview")).toBeVisible();

    await agentDetailPage.openSection("Chat");
    await expect(page.getByLabel("Message input")).toBeEnabled();
  });

  // On desktop the path bar names the Agent; the page header is the phone's.
  test("shows configured messaging platform icons in the phone header", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await agentDetailPage.goto(MOCK_AGENT_ID);

    await expect(page.getByAltText("Slack")).toBeVisible();
    await expect(page.getByAltText("Discord")).toBeVisible();
  });

  test("shows model name in the phone header", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await agentDetailPage.goto(MOCK_AGENT_ID);

    await expect(page.getByRole("main").getByText("gpt-5-mini", { exact: true }).first()).toBeVisible();
  });

  test("disables web chat until the Agent is working", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentHealthRequest({
      body: { status: "initializing" },
    });
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const path = new URL(route.request().url()).pathname;
      const body = path.endsWith("/threads") || path.endsWith("/messages") ? [] : ": keep-alive\n\n";
      await route.fulfill({
        status: 200,
        contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
        body: typeof body === "string" ? body : JSON.stringify(body),
      });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);

    await expect(page.getByLabel("Message input")).toBeDisabled();
  });

  test("restores the Agent working indicator from message history", async ({ page }) => {
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/messages")) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify([
            {
              id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
              direction: "INBOUND",
              content: "Still working on this",
              occurred_at: "2026-09-01T08:00:00Z",
              delivery_status: "PROCESSING",
              cancel_requested_at: null,
              error_message: null,
            },
          ]),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
        body: path.endsWith("/stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();
    await page.getByRole("complementary").getByRole("link", { name: "Chat", exact: true }).click();

    await expect(page.getByRole("status").filter({ hasText: "Maya is working" })).toBeVisible();
  });

  test("shows the provider failure reason in web chat", async ({ page }) => {
    const errorMessage =
      "The provider reports exhausted credits or billing; add credits to the provider account, then retry (HTTP 402)";
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/messages")) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify([
            {
              id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
              direction: "INBOUND",
              content: "hello",
              occurred_at: "2026-09-01T08:00:00Z",
              delivery_status: "DEAD_LETTERED",
              cancel_requested_at: null,
              error_message: errorMessage,
            },
          ]),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
        body: path.endsWith("/stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();
    await page.getByRole("complementary").getByRole("link", { name: "Chat", exact: true }).click();

    const failureNotice = page.getByRole("alert").filter({ hasText: "I couldn't process that message" });
    await expect(failureNotice).toContainText(errorMessage);
  });

  test("loads earlier web chat messages and more chats on request", async ({ page }) => {
    const webChatId = (index: number) => `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
    const message = (index: number, content: string) => ({
      id: webChatId(index),
      direction: "INBOUND",
      content,
      occurred_at: "2026-09-01T08:00:00Z",
      delivery_status: "SUCCEEDED",
      cancel_requested_at: null,
      error_message: null,
    });
    const thread = (index: number, title: string) => ({
      thread_id: `thread-${index}`,
      title,
      last_message_id: webChatId(1000 + index),
      last_occurred_at: "2026-09-01T08:00:00Z",
      last_content: title,
    });
    const earlierRequests: (string | null)[] = [];
    const moreThreadRequests: (string | null)[] = [];
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/messages")) {
        const beforeId = url.searchParams.get("before_id");
        earlierRequests.push(beforeId);
        const body = beforeId
          ? [message(0, "The very first message")]
          : Array.from({ length: 100 }, (_, i) => message(i + 1, `Recent message ${i + 1}`));
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        const beforeMessageId = url.searchParams.get("before_message_id");
        moreThreadRequests.push(beforeMessageId);
        const body = beforeMessageId
          ? [thread(0, "The oldest chat")]
          : Array.from({ length: 100 }, (_, i) => thread(i + 1, `Recent chat ${i + 1}`));
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      await route.fulfill({ status: 200, contentType: "text/event-stream", body: ": keep-alive\n\n" });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Recent message 100")).toBeVisible();
    await expect(page.getByText("The very first message")).toHaveCount(0);

    await page.getByRole("button", { name: "Load earlier messages" }).click();

    await expect(page.getByText("The very first message")).toBeVisible();
    await expect(page.getByRole("button", { name: "Load earlier messages" })).toHaveCount(0);
    expect(earlierRequests).toContain(webChatId(1));

    await page.getByRole("button", { name: "Show more", exact: true }).click();

    await expect(page.getByText("The oldest chat").first()).toBeVisible();
    expect(moreThreadRequests).toContain(webChatId(1100));
  });

  test("resumes the web chat stream from the first unsettled message and keeps the chat list live", async ({
    page,
  }) => {
    const webChatId = (index: number) => `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
    const message = (index: number, direction: string, content: string, deliveryStatus: string) => ({
      id: webChatId(index),
      direction,
      content,
      occurred_at: "2026-09-01T08:00:00Z",
      delivery_status: deliveryStatus,
      cancel_requested_at: null,
      error_message: null,
    });
    const thread = (index: number, title: string) => ({
      thread_id: `thread-${index}`,
      title,
      last_message_id: webChatId(1000 + index),
      last_occurred_at: "2026-09-01T08:00:00Z",
      last_content: title,
    });
    const streamFromIds: (string | null)[] = [];
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/messages")) {
        const body = [
          message(1, "INBOUND", "Answered already", "SUCCEEDED"),
          message(2, "INBOUND", "Still being worked on", "PENDING"),
          message(3, "OUTBOUND", "A note from the agent", "SUCCEEDED"),
        ];
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify([thread(1, "Existing chat")]),
        });
        return;
      }
      if (url.pathname.endsWith("/threads/stream")) {
        const frame = JSON.stringify([thread(2, "Started in another tab"), thread(1, "Existing chat")]);
        await route.fulfill({ status: 200, contentType: "text/event-stream", body: `data: ${frame}\n\n` });
        return;
      }
      if (url.pathname.endsWith("/web-chat/stream")) {
        streamFromIds.push(url.searchParams.get("from_id"));
        await route.fulfill({ status: 200, contentType: "text/event-stream", body: ": keep-alive\n\n" });
        return;
      }
      await route.fulfill({ json: { ...thread(1, "Existing chat"), thread_id: "main", archived: false } });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("A note from the agent")).toBeVisible();

    await expect(page.getByText("Started in another tab").first()).toBeVisible();
    await expect.poll(() => streamFromIds[0]).toBe(webChatId(2));
  });

  test("a message the stream adds while earlier messages load stays in the chat", async ({ page }) => {
    const webChatId = (index: number) => `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
    const message = (index: number, content: string) => ({
      id: webChatId(index),
      direction: "INBOUND",
      content,
      occurred_at: "2026-09-01T08:00:00Z",
      delivery_status: "SUCCEEDED",
      cancel_requested_at: null,
      error_message: null,
    });
    let releaseStream = () => {};
    const streamHeld = new Promise<void>((resolve) => (releaseStream = resolve));
    let releaseEarlier = () => {};
    const earlierHeld = new Promise<void>((resolve) => (releaseEarlier = resolve));
    let streams = 0;
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/messages")) {
        const earlier = url.searchParams.get("before_id");
        if (earlier) await earlierHeld;
        const body = earlier
          ? [message(100, "The very first message")]
          : Array.from({ length: 100 }, (_, i) => message(101 + i, `Recent message ${i + 1}`));
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/web-chat/stream") && ++streams === 1) {
        await streamHeld;
        const frame = JSON.stringify(message(201, "Arrived while loading"));
        await route.fulfill({ status: 200, contentType: "text/event-stream", body: `data: ${frame}\n\n` });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: url.pathname.endsWith("stream") ? "text/event-stream" : "application/json",
        body: url.pathname.endsWith("stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Recent message 100")).toBeVisible();
    await page.getByRole("button", { name: "Load earlier messages" }).click();
    await expect(page.getByRole("button", { name: "Loading earlier messages…" })).toBeVisible();
    releaseStream();
    await expect(page.getByText("Arrived while loading")).toBeVisible();
    releaseEarlier();

    await expect(page.getByText("The very first message")).toBeVisible();
    await expect(page.getByText("Arrived while loading")).toBeVisible();
  });

  test("the chat stream resumes from what it has seen, not from a message this tab just sent", async ({ page }) => {
    const webChatId = (index: number) => `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
    const message = (index: number, direction: string, content: string, deliveryStatus: string) => ({
      id: webChatId(index),
      direction,
      content,
      occurred_at: "2026-09-01T08:00:00Z",
      delivery_status: deliveryStatus,
      cancel_requested_at: null,
      error_message: null,
    });
    let releaseStream = () => {};
    const streamHeld = new Promise<void>((resolve) => (releaseStream = resolve));
    const streamFromIds: (string | null)[] = [];
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/messages") && route.request().method() === "POST") {
        await route.fulfill({ status: 202, json: message(5, "INBOUND", "Sent from this tab", "PENDING") });
        return;
      }
      if (url.pathname.endsWith("/messages")) {
        const body = [
          message(1, "INBOUND", "Hello", "SUCCEEDED"),
          message(2, "OUTBOUND", "Hi, how can I help?", "SUCCEEDED"),
        ];
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/web-chat/stream")) {
        streamFromIds.push(url.searchParams.get("from_id"));
        if (streamFromIds.length === 1) await streamHeld;
        const body =
          streamFromIds.length === 2
            ? `data: ${JSON.stringify(message(4, "INBOUND", "Sent from another tab", "SUCCEEDED"))}\n\n`
            : ": keep-alive\n\n";
        await route.fulfill({ status: 200, contentType: "text/event-stream", body });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: url.pathname.endsWith("stream") ? "text/event-stream" : "application/json",
        body: url.pathname.endsWith("stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Hi, how can I help?")).toBeVisible();
    await page.getByRole("textbox", { name: "Message input" }).fill("Sent from this tab");
    await page.getByRole("button", { name: "Send message" }).click();
    await expect(page.getByText("Sent from this tab")).toBeVisible();
    releaseStream();

    await expect.poll(() => streamFromIds.slice(0, 2)).toEqual([webChatId(2), webChatId(2)]);
    await expect(page.getByText("Sent from another tab")).toBeVisible();
  });

  test("after leaving Chat and coming back, the stream still resumes from what it has seen, in time order", async ({
    page,
  }) => {
    const webChatId = (index: number) => `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
    const message = (index: number, direction: string, content: string, deliveryStatus: string) => ({
      id: webChatId(index),
      direction,
      content,
      occurred_at: "2026-09-01T08:00:00Z",
      delivery_status: deliveryStatus,
      cancel_requested_at: null,
      error_message: null,
    });
    const streamFromIds: (string | null)[] = [];
    let replay = false;
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/messages") && route.request().method() === "POST") {
        await route.fulfill({ status: 202, json: message(5, "INBOUND", "Sent from this tab", "PENDING") });
        return;
      }
      if (url.pathname.endsWith("/messages")) {
        const body = [
          message(1, "INBOUND", "Hello", "SUCCEEDED"),
          message(2, "OUTBOUND", "Hi, how can I help?", "SUCCEEDED"),
        ];
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/web-chat/stream")) {
        streamFromIds.push(url.searchParams.get("from_id"));
        const body = replay
          ? `data: ${JSON.stringify(message(4, "INBOUND", "Sent from another tab", "SUCCEEDED"))}\n\n`
          : ": keep-alive\n\n";
        await route.fulfill({ status: 200, contentType: "text/event-stream", body });
        return;
      }
      const one = url.pathname.match(/\/threads\/([^/]+)\/details$/)?.[1];
      if (one) {
        await route.fulfill({
          json: {
            thread_id: one,
            title: "Main chat",
            last_message_id: null,
            last_occurred_at: null,
            last_content: null,
            archived: false,
          },
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: url.pathname.endsWith("stream") ? "text/event-stream" : "application/json",
        body: url.pathname.endsWith("stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Hi, how can I help?")).toBeVisible();
    await page.getByRole("textbox", { name: "Message input" }).fill("Sent from this tab");
    await page.getByRole("button", { name: "Send message" }).click();
    await expect(page.getByText("Sent from this tab")).toBeVisible();

    await agentDetailPage.openSection("Overview");
    await expect(page.getByTestId("agent-about-overview")).toBeVisible();
    replay = true;
    const connectionsBefore = streamFromIds.length;
    await agentDetailPage.openSection("Chat");

    await expect.poll(() => streamFromIds.length).toBeGreaterThan(connectionsBefore);
    expect(streamFromIds[connectionsBefore]).toBe(webChatId(2));
    await expect(page.getByText(/^Sent from (this|another) tab$/)).toHaveText([
      "Sent from another tab",
      "Sent from this tab",
    ]);
    await expect(page.getByRole("button", { name: "Stop generating" })).toBeVisible();
  });

  for (const reducedMotion of ["no-preference", "reduce"] as const) {
    test(`types in a chat's new title unless motion is reduced (${reducedMotion})`, async ({ page }) => {
      const generated = "Greeting the agent";
      const thread = (title: string) => ({
        thread_id: "thread-1",
        title,
        last_message_id: "00000000-0000-4000-8000-000000000001",
        last_occurred_at: "2026-09-01T08:00:00Z",
        last_content: "Hi! How can I help?",
      });
      let listedTitle = "hello there";
      let releaseStream = () => {};
      const streamReleased = new Promise<void>((resolve) => (releaseStream = resolve));
      await page.emulateMedia({ reducedMotion });
      await page.addInitScript(() => {
        const seen: string[] = [];
        Object.assign(window, { typedTitles: seen });
        new MutationObserver(() => {
          document
            .querySelectorAll('span[aria-hidden="true"]:has(+ span.sr-only)')
            .forEach((span) => seen.push(span.textContent ?? ""));
        }).observe(document, { subtree: true, childList: true, characterData: true });
      });
      await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
        if (new URL(route.request().url()).pathname.endsWith("/details")) {
          await route.fallback();
          return;
        }
        const path = new URL(route.request().url()).pathname;
        if (path.endsWith("/threads")) {
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify([thread(listedTitle)]),
          });
          return;
        }
        if (path.endsWith("/threads/stream")) {
          await streamReleased;
          const frame = JSON.stringify([thread(generated)]);
          await route.fulfill({ status: 200, contentType: "text/event-stream", body: `data: ${frame}\n\n` });
          return;
        }
        await route.fulfill({
          status: 200,
          contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
          body: path.endsWith("/stream") ? ": keep-alive\n\n" : "[]",
        });
      });

      await agentDetailPage.gotoChat(MOCK_AGENT_ID);
      await expect(page.getByText("hello there", { exact: true }).first()).toBeVisible();
      listedTitle = generated;
      releaseStream();

      await expect(page.getByText(generated, { exact: true }).first()).toBeVisible();
      await expect(page.locator("span.sr-only", { hasText: generated })).toHaveCount(0);
      const typed = await page.evaluate(() => (window as unknown as { typedTitles: string[] }).typedTitles);
      const partial = typed.filter(
        (text) => text.length > 0 && text.length < generated.length && generated.startsWith(text),
      );
      if (reducedMotion === "reduce") {
        expect(typed).toEqual([]);
      } else {
        expect(partial.length).toBeGreaterThan(1);
      }
    });
  }

  test("a chat opened by its link stays read-only until it is known not to be archived", async ({ page }) => {
    let releaseDetails = () => {};
    const detailsHeld = new Promise<void>((resolve) => (releaseDetails = resolve));
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      const url = new URL(route.request().url());
      const one = url.pathname.match(/\/threads\/([^/]+)\/details$/)?.[1];
      if (one) {
        if (one === "thread-linked") await detailsHeld;
        await route.fulfill({
          json: {
            thread_id: one,
            title: "Linked chat",
            last_message_id: null,
            last_occurred_at: null,
            last_content: null,
            archived: false,
          },
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: url.pathname.endsWith("stream") ? "text/event-stream" : "application/json",
        body: url.pathname.endsWith("stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=chat&thread=thread-linked`);
    await expect(page.getByLabel("Message input")).toBeVisible();
    await expect(page.getByLabel("Message input")).toBeDisabled();

    releaseDetails();

    await expect(page.getByLabel("Message input")).toBeEnabled();
  });

  test("a chat archived in another tab shows up under Archived without reloading", async ({ page }) => {
    const elsewhere = {
      thread_id: "thread-elsewhere",
      title: "Archived elsewhere",
      last_message_id: "00000000-0000-4000-8000-000000000001",
      last_occurred_at: "2026-09-01T08:00:00Z",
      last_content: "Archived elsewhere",
      archived: true,
    };
    let archivedElsewhere = false;
    let releaseStream = () => {};
    const streamHeld = new Promise<void>((resolve) => (releaseStream = resolve));
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        const body = url.searchParams.get("archived") === "true" && archivedElsewhere ? [elsewhere] : [];
        await route.fulfill({ json: body });
        return;
      }
      if (url.pathname.endsWith("/threads/stream")) {
        await streamHeld;
        await route.fulfill({ status: 200, contentType: "text/event-stream", body: "data: []\n\n" });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: url.pathname.endsWith("stream") ? "text/event-stream" : "application/json",
        body: url.pathname.endsWith("stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await page.getByRole("button", { name: "Archived" }).locator("visible=true").click();
    await expect(page.getByText("No archived chats").locator("visible=true")).toBeVisible();

    archivedElsewhere = true;
    releaseStream();

    await expect(page.getByText("Archived elsewhere").locator("visible=true").first()).toBeVisible();
  });

  for (const listed of [false, true]) {
    test(`a chat-list update ${listed ? "that lists the open chat keeps it writable" : "without the open chat makes it read-only until it is read again"}`, async ({
      page,
    }) => {
      const chatA = {
        thread_id: "thread-a",
        title: "Chat A",
        last_message_id: "00000000-0000-4000-8000-000000000001",
        last_occurred_at: "2026-09-01T08:00:00Z",
        last_content: "Hello",
      };
      let detailReads = 0;
      let isUnavailable = false;
      let releaseStream = () => {};
      const streamHeld = new Promise<void>((resolve) => (releaseStream = resolve));
      await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
        const url = new URL(route.request().url());
        if (url.pathname.endsWith("/threads/thread-a/details")) {
          detailReads += 1;
          if (isUnavailable) {
            await route.fulfill({ status: 500, json: { detail: "unavailable" } });
            return;
          }
          await route.fulfill({ json: { ...chatA, archived: false } });
          return;
        }
        if (url.pathname.endsWith("/details")) {
          await route.fallback();
          return;
        }
        if (url.pathname.endsWith("/threads/stream")) {
          await streamHeld;
          const frame = listed ? [chatA] : [];
          await route.fulfill({
            status: 200,
            contentType: "text/event-stream",
            body: `data: ${JSON.stringify(frame)}\n\n`,
          });
          return;
        }
        if (url.pathname.endsWith("/threads")) {
          await route.fulfill({ json: url.searchParams.get("archived") === "true" ? [] : [chatA] });
          return;
        }
        await route.fulfill({
          status: 200,
          contentType: url.pathname.endsWith("stream") ? "text/event-stream" : "application/json",
          body: url.pathname.endsWith("stream") ? ": keep-alive\n\n" : "[]",
        });
      });

      await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=chat&thread=thread-a`);
      await expect(
        page
          .getByRole("button", { name: /Chat A/ })
          .locator("visible=true")
          .first(),
      ).toBeVisible();
      await expect(page.getByLabel("Message input")).toBeEnabled();
      const readsBefore = detailReads;
      isUnavailable = true;

      releaseStream();

      if (listed) {
        await page.waitForTimeout(1000);
        expect(detailReads).toBe(readsBefore);
        await expect(page.getByLabel("Message input")).toBeEnabled();
      } else {
        await expect.poll(() => detailReads).toBeGreaterThan(readsBefore);
        await expect(page.getByLabel("Message input")).toBeDisabled();
      }
    });
  }

  test("a chat archived elsewhere while Chat was closed is read again when it is reopened", async ({ page }) => {
    const chatA = {
      thread_id: "thread-a",
      title: "Chat A",
      last_message_id: "00000000-0000-4000-8000-000000000001",
      last_occurred_at: "2026-09-01T08:00:00Z",
      last_content: "Hello",
    };
    let detailReads = 0;
    let isArchivedElsewhere = false;
    let releaseRead = () => {};
    const rereadHeld = new Promise<void>((resolve) => (releaseRead = resolve));
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/threads/thread-a/details")) {
        detailReads += 1;
        const archived = isArchivedElsewhere;
        if (archived) await rereadHeld;
        await route.fulfill({ json: { ...chatA, archived } });
        return;
      }
      if (url.pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      if (url.pathname.endsWith("/threads/stream")) {
        await route.fulfill({ status: 503, body: "" });
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        await route.fulfill({ json: url.searchParams.get("archived") === "true" ? [] : [chatA] });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: url.pathname.endsWith("stream") ? "text/event-stream" : "application/json",
        body: url.pathname.endsWith("stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=chat&thread=thread-a`);
    await expect(
      page
        .getByRole("button", { name: /Chat A/ })
        .locator("visible=true")
        .first(),
    ).toBeVisible();
    await expect(page.getByLabel("Message input")).toBeEnabled();
    const readsBefore = detailReads;
    isArchivedElsewhere = true;
    await agentDetailPage.openSection("Overview");
    await expect(page.getByTestId("agent-about-overview")).toBeVisible();
    await agentDetailPage.openSection("Chat");
    await page
      .getByRole("button", { name: /Chat A/ })
      .locator("visible=true")
      .first()
      .click();

    await expect.poll(() => detailReads).toBeGreaterThan(readsBefore);
    await expect(page.getByLabel("Message input")).toBeDisabled();
    releaseRead();
    await expect(page.getByRole("button", { name: "Restore chat" })).toBeVisible();
  });

  test("lists archived web chats and restores one", async ({ page }) => {
    let restored = false;
    const restoreRequests: string[] = [];
    const oldChat = {
      thread_id: "thread-old",
      title: "Quarterly report",
      last_message_id: "00000000-0000-4000-8000-000000000001",
      last_occurred_at: "2026-09-01T08:00:00Z",
      last_content: "Here is the summary",
    };
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/restore") && route.request().method() === "POST") {
        restoreRequests.push(url.pathname);
        restored = true;
        await route.fulfill({ status: 204, body: "" });
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        const archived = url.searchParams.get("archived") === "true";
        const body = archived === restored ? [] : [oldChat];
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/messages")) {
        await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
        return;
      }
      await route.fulfill({ status: 200, contentType: "text/event-stream", body: ": keep-alive\n\n" });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Quarterly report")).toHaveCount(0);

    const archivedToggle = page.getByRole("button", { name: "Archived" }).locator("visible=true");
    await archivedToggle.click();
    await page.getByRole("button", { name: "Restore Quarterly report" }).locator("visible=true").click();

    await expect(page.getByText("No archived chats").locator("visible=true")).toBeVisible();
    await expect(page.getByText("Quarterly report").locator("visible=true")).toBeVisible();
    expect(restoreRequests).toEqual([expect.stringContaining("/web-chat/threads/thread-old/restore")]);
  });

  test("shows the answer while the agent writes it, then the reply in its place", async ({ page }) => {
    let replied = false;
    const question = (deliveryStatus: string, liveText: string | null) => ({
      id: "00000000-0000-4000-8000-000000000001",
      direction: "INBOUND",
      content: "What's the weather?",
      occurred_at: "2026-09-01T08:00:00Z",
      delivery_status: deliveryStatus,
      cancel_requested_at: null,
      error_message: null,
      live_text: liveText,
    });
    const reply = {
      id: "00000000-0000-4000-8000-000000000002",
      direction: "OUTBOUND",
      content: "It is sunny all day.",
      occurred_at: "2026-09-01T08:00:05Z",
      delivery_status: "SUCCEEDED",
      cancel_requested_at: null,
      error_message: null,
      live_text: null,
    };
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/messages")) {
        const body = [question("PROCESSING", "It is sunny")];
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
        return;
      }
      if (url.pathname.endsWith("/web-chat/stream") && replied) {
        const frames = [question("SUCCEEDED", null), reply].map((m) => `data: ${JSON.stringify(m)}\n\n`).join("");
        await route.fulfill({ status: 200, contentType: "text/event-stream", body: frames });
        return;
      }
      await route.fulfill({ status: 200, contentType: "text/event-stream", body: ": keep-alive\n\n" });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("It is sunny", { exact: true })).toBeVisible();

    replied = true;

    await expect(page.getByText("It is sunny all day.")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("It is sunny", { exact: true })).toHaveCount(0);
  });

  test("shows what the agent is doing in the working line, not as its answer", async ({ page }) => {
    let answering = false;
    const question = (liveText: string | null, liveStatus: string | null) => ({
      id: "00000000-0000-4000-8000-000000000001",
      direction: "INBOUND",
      content: "Am I allowed to deploy?",
      occurred_at: "2026-09-01T08:00:00Z",
      delivery_status: "PROCESSING",
      cancel_requested_at: null,
      error_message: null,
      live_text: liveText,
      live_status: liveStatus,
    });
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/messages")) {
        const body = [question(null, "Let me check my role scope first.")];
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
        return;
      }
      if (url.pathname.endsWith("/web-chat/stream") && answering) {
        const frame = `data: ${JSON.stringify(question("Yes, you can deploy.", null))}\n\n`;
        await route.fulfill({ status: 200, contentType: "text/event-stream", body: frame });
        return;
      }
      await route.fulfill({ status: 200, contentType: "text/event-stream", body: ": keep-alive\n\n" });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    const workingLine = page.locator('[data-slot="aui_assistant-message-indicator"]');
    await expect(workingLine).toHaveText("Let me check my role scope first.");
    await expect(page.getByText("Let me check my role scope first.")).toHaveCount(1);

    answering = true;

    await expect(page.getByText("Yes, you can deploy.", { exact: true })).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("Let me check my role scope first.")).toHaveCount(0);
  });

  test("archiving the open main chat moves to another chat and keeps it read-only until restored", async ({ page }) => {
    const archived = new Set<string>();
    const restoreRequests: string[] = [];
    const chat = (threadId: string, title: string, index: number) => ({
      thread_id: threadId,
      title,
      last_message_id: `00000000-0000-4000-8000-00000000000${index}`,
      last_occurred_at: "2026-09-01T08:00:00Z",
      last_content: `${title} last message`,
    });
    const chats = [chat("main", "Main chat", 1), chat("thread-trip", "Trip plans", 2)];
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      const url = new URL(route.request().url());
      const method = route.request().method();
      if (method === "DELETE" && url.pathname.endsWith("/threads/main")) {
        archived.add("main");
        await route.fulfill({ status: 204, body: "" });
        return;
      }
      if (method === "POST" && url.pathname.endsWith("/threads/main/restore")) {
        restoreRequests.push(url.pathname);
        archived.delete("main");
        await route.fulfill({ status: 204, body: "" });
        return;
      }
      const one = url.pathname.match(/\/threads\/([^/]+)\/details$/)?.[1];
      if (method === "GET" && one) {
        const found = chats.find((c) => c.thread_id === one) ?? chat(one, "New chat", 9);
        await route.fulfill({ json: { ...found, archived: archived.has(one) } });
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        const wantArchived = url.searchParams.get("archived") === "true";
        const body = chats.filter((c) => archived.has(c.thread_id) === wantArchived);
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      if (url.pathname.endsWith("/messages")) {
        const threadId = url.searchParams.get("thread_id") ?? "main";
        const body = [
          {
            id: threadId === "main" ? "00000000-0000-4000-8000-000000000001" : "00000000-0000-4000-8000-000000000002",
            direction: "OUTBOUND",
            content: threadId === "main" ? "Hello from the main chat" : "Hello from the trip chat",
            occurred_at: "2026-09-01T08:00:00Z",
            delivery_status: "SUCCEEDED",
            cancel_requested_at: null,
            error_message: null,
          },
        ];
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        return;
      }
      await route.fulfill({ status: 200, contentType: "text/event-stream", body: ": keep-alive\n\n" });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Hello from the main chat")).toBeVisible();

    const mainChatItem = page.locator("div.group").filter({ hasText: "Main chat" }).locator("visible=true");
    await mainChatItem.getByRole("button", { name: "Thread options" }).click();
    await page.getByRole("menuitem", { name: "Archive" }).click();
    await page.getByRole("button", { name: "Archive", exact: true }).click();

    await expect(page.getByText("Hello from the trip chat")).toBeVisible();
    await expect(page).toHaveURL(/thread=thread-trip/);
    await expect(page.locator("div.group").filter({ hasText: "Main chat" }).locator("visible=true")).toHaveCount(0);

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Hello from the trip chat")).toBeVisible();
    await expect(page.getByText("Hello from the main chat")).toHaveCount(0);
    await expect(page.getByLabel("Message input")).toBeEnabled();

    await page.getByRole("button", { name: "Archived" }).locator("visible=true").click();
    await page
      .getByRole("button", { name: /^Main chat/ })
      .locator("visible=true")
      .click();

    await expect(page.getByText("Hello from the main chat")).toBeVisible();
    await expect(page.getByText("This chat is archived. Restore it to keep chatting.")).toBeVisible();
    await expect(page.getByLabel("Message input")).toBeDisabled();

    await page.getByRole("button", { name: "Restore chat" }).click();

    await expect(page.getByText("This chat is archived. Restore it to keep chatting.")).toHaveCount(0);
    expect(restoreRequests).toEqual([expect.stringContaining("/web-chat/threads/main/restore")]);
  });

  test("a chat archived past the first page of archived chats opens read-only, and an archived Main is skipped", async ({
    page,
  }) => {
    const chat = (threadId: string, title: string, index: number, isArchived = false) => ({
      thread_id: threadId,
      title,
      last_message_id: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
      last_occurred_at: "2026-09-01T08:00:00Z",
      last_content: `${title} last message`,
      archived: isArchived,
    });
    const newerArchived = Array.from({ length: 100 }, (_, i) => chat(`archived-${i}`, `Archived ${i}`, 100 + i, true));
    const archivedIds = new Set(["main", "thread-old"]);
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      const url = new URL(route.request().url());
      const one = url.pathname.match(/\/threads\/([^/]+)\/details$/)?.[1];
      if (one) {
        await route.fulfill({ json: chat(one, one === "main" ? "Main chat" : "An old chat", 1, archivedIds.has(one)) });
        return;
      }
      if (url.pathname.endsWith("/threads")) {
        const body =
          url.searchParams.get("archived") === "true" ? newerArchived : [chat("thread-trip", "Trip plans", 2)];
        await route.fulfill({ json: body });
        return;
      }
      if (url.pathname.endsWith("/messages")) {
        const threadId = url.searchParams.get("thread_id");
        await route.fulfill({
          json: [
            {
              id:
                threadId === "thread-old"
                  ? "00000000-0000-4000-8000-000000000001"
                  : "00000000-0000-4000-8000-000000000002",
              direction: "OUTBOUND",
              content: threadId === "thread-old" ? "Hello from the old chat" : "Hello from the trip chat",
              occurred_at: "2026-09-01T08:00:00Z",
              delivery_status: "SUCCEEDED",
              cancel_requested_at: null,
              error_message: null,
            },
          ],
        });
        return;
      }
      await route.fulfill({ status: 200, contentType: "text/event-stream", body: ": keep-alive\n\n" });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Hello from the trip chat")).toBeVisible();
    await expect(page).toHaveURL(/thread=thread-trip/);

    await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=chat&thread=thread-old`);
    await expect(page.getByText("Hello from the old chat")).toBeVisible();
    await expect(page.getByText("This chat is archived. Restore it to keep chatting.")).toBeVisible();
    await expect(page.getByLabel("Message input")).toBeDisabled();
  });

  test("attaches a file to a message and lists sent files, marking ones no longer available", async ({ page }) => {
    const fileId = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
    const artifact = {
      id: fileId,
      filename: "numbers.csv",
      size: 17,
      content_type: "text/csv",
      checksum: "0".repeat(64),
      state: "READY",
      source: "user",
      published_at: "2026-09-01T08:00:00Z",
      workflow_id: null,
      run_id: null,
      step_id: null,
      attempt_id: null,
    };
    const sent: unknown[] = [];
    await page.route("**/api/v1/organizations/*/agents/*/artifacts**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      const body = path.endsWith("/storage") ? { state: "READY", max_bytes: 1_000_000 } : artifact;
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    });
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/messages") && route.request().method() === "POST") {
        sent.push(route.request().postDataJSON());
        await route.fulfill({
          status: 202,
          contentType: "application/json",
          body: JSON.stringify({
            id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
            direction: "INBOUND",
            content: "What do these show?",
            occurred_at: "2026-09-01T08:01:00Z",
            delivery_status: "PENDING",
            cancel_requested_at: null,
            attachments: [{ id: fileId, filename: "numbers.csv", content_type: "text/csv", size: 17, available: true }],
          }),
        });
        return;
      }
      if (path.endsWith("/messages")) {
        const earlier = {
          id: "ffffffff-ffff-4fff-8fff-ffffffffffff",
          direction: "INBOUND",
          content: "Last month's numbers",
          occurred_at: "2026-08-01T08:00:00Z",
          delivery_status: "SUCCEEDED",
          cancel_requested_at: null,
          attachments: [
            {
              id: "99999999-9999-4999-8999-999999999999",
              filename: "july.csv",
              content_type: "text/csv",
              size: 9,
              available: false,
            },
          ],
        };
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([earlier]) });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
        body: path.endsWith("/stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("july.csv")).toBeVisible();
    await expect(page.getByText("Unavailable")).toBeVisible();

    const chooser = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: "Attach files" }).click();
    await (
      await chooser
    ).setFiles({ name: "numbers.csv", mimeType: "text/csv", buffer: Buffer.from("quarterly numbers") });
    await expect(page.getByRole("button", { name: "Remove numbers.csv" })).toBeVisible();
    await page.getByRole("textbox", { name: "Message input" }).fill("What do these show?");
    await page.getByRole("button", { name: "Send message" }).click();

    await expect
      .poll(() => sent)
      .toEqual([{ text: "What do these show?", thread_id: "main", attachment_ids: [fileId] }]);
    await expect(page.getByRole("button", { name: "Download numbers.csv" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Remove numbers.csv" })).toHaveCount(0);
  });

  test("a file that fails to upload stays in the composer as failed and can be removed", async ({ page }) => {
    const artifacts = new ArtifactDataSupport(page);
    artifacts.uploadFailure = { status: 500, detail: "Storage unavailable" };
    await artifacts.intercept(MOCK_AGENT_ID);
    await dataSupportPage.agents.interceptWebChatHistory([]);

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await agentDetailPage.attachChatFiles([
      { name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("notes") },
    ]);

    await expect(page.getByText("Upload failed")).toBeVisible();
    expect(artifacts.uploads).toBe(1);
    await page.getByRole("button", { name: "Remove notes.txt" }).click();
    await expect(page.getByText("notes.txt")).toHaveCount(0);
  });

  async function interceptChatUploads(page: Page, { hold, fail }: { hold?: string; fail?: string }) {
    const ids = new Map<string, string>();
    const deleted: string[] = [];
    const sent: unknown[] = [];
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    const artifact = (filename: string, id: string) => ({
      id,
      filename,
      size: 5,
      content_type: "text/plain",
      checksum: "0".repeat(64),
      state: "READY",
      source: "user",
      published_at: "2026-09-01T08:00:00Z",
      workflow_id: null,
      run_id: null,
      step_id: null,
      attempt_id: null,
    });
    await page.route("**/api/v1/organizations/*/agents/*/artifacts**", async (route, request) => {
      const path = new URL(request.url()).pathname;
      if (path.endsWith("/storage")) {
        await route.fulfill({ json: { state: "READY", max_bytes: 1_000_000 } });
        return;
      }
      if (request.method() === "POST") {
        const filename = (request.postDataJSON() as { filename: string }).filename;
        const id = `0000000${ids.size + 1}-0000-4000-8000-000000000000`;
        ids.set(filename, id);
        await route.fulfill({ status: 201, json: { ...artifact(filename, id), state: "PENDING" } });
        return;
      }
      const id = path.split("/").at(path.endsWith("/content") ? -2 : -1)!;
      const filename = [...ids].find(([, candidate]) => candidate === id)?.[0] ?? "";
      if (request.method() === "DELETE") {
        deleted.push(filename);
        await route.fulfill({ status: 204 });
        return;
      }
      if (filename === hold) await held;
      if (filename === fail) {
        await route.fulfill({ status: 500, json: { detail: "Storage unavailable" } });
        return;
      }
      await route.fulfill({ json: artifact(filename, id) });
    });
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route, request) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const path = new URL(request.url()).pathname;
      if (path.endsWith("/messages") && request.method() === "POST") {
        sent.push(request.postDataJSON());
        await route.fulfill({
          status: 202,
          json: {
            id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
            direction: "INBOUND",
            content: "Files",
            occurred_at: "2026-09-01T08:01:00Z",
            delivery_status: "PENDING",
            cancel_requested_at: null,
            attachments: [],
          },
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
        body: path.endsWith("/stream") ? ": keep-alive\n\n" : "[]",
      });
    });
    return { ids, deleted, sent, release };
  }

  test("a file removed while its upload holds up Send is left out of the message", async ({ page }) => {
    const uploads = await interceptChatUploads(page, { hold: "slow.txt" });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await agentDetailPage.attachChatFiles([
      { name: "fast.txt", mimeType: "text/plain", buffer: Buffer.from("fast") },
      { name: "slow.txt", mimeType: "text/plain", buffer: Buffer.from("slow") },
    ]);
    await expect(page.getByText("Uploading…")).toHaveCount(1);
    await page.getByRole("textbox", { name: "Message input" }).fill("Files");
    await page.getByRole("button", { name: "Send message" }).click();
    await page.getByRole("button", { name: "Remove slow.txt" }).click();
    uploads.release();

    await expect
      .poll(() => uploads.sent)
      .toEqual([{ text: "Files", thread_id: "main", attachment_ids: [uploads.ids.get("fast.txt")] }]);
    await expect.poll(() => uploads.deleted).toEqual(["slow.txt"]);
  });

  test("when an upload fails during Send, removing it and sending again still sends the file that uploaded", async ({
    page,
  }) => {
    const uploads = await interceptChatUploads(page, { hold: "broken.txt", fail: "broken.txt" });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await agentDetailPage.attachChatFiles([
      { name: "good.txt", mimeType: "text/plain", buffer: Buffer.from("good") },
      { name: "broken.txt", mimeType: "text/plain", buffer: Buffer.from("bad") },
    ]);
    await expect(page.getByText("Uploading…")).toHaveCount(1);
    await page.getByRole("textbox", { name: "Message input" }).fill("Files");
    await page.getByRole("button", { name: "Send message" }).click();
    uploads.release();
    await expect(page.getByText("Upload failed")).toBeVisible();
    await expect(page.getByRole("button", { name: "Remove good.txt" })).toBeVisible();
    await page.getByRole("button", { name: "Remove broken.txt" }).click();
    await page.getByRole("button", { name: "Send message" }).click();

    await expect
      .poll(() => uploads.sent)
      .toEqual([{ text: "Files", thread_id: "main", attachment_ids: [uploads.ids.get("good.txt")] }]);
    expect(uploads.deleted).toEqual([]);
  });

  test("stops the active web chat generation", async ({ page }) => {
    let deliveryStatus = "PROCESSING";
    let stopRequests = 0;
    await page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/stop") && route.request().method() === "POST") {
        stopRequests += 1;
        deliveryStatus = "CANCELLED";
        await route.fulfill({ status: 204, body: "" });
        return;
      }
      if (path.endsWith("/messages")) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify([
            {
              id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
              direction: "INBOUND",
              content: "Stop this work",
              occurred_at: "2026-09-01T08:00:00Z",
              delivery_status: deliveryStatus,
              cancel_requested_at: null,
              error_message: null,
            },
          ]),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
        body: path.endsWith("/stream") ? ": keep-alive\n\n" : "[]",
      });
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await page.getByRole("button", { name: "Stop generating" }).click();

    await expect.poll(() => stopRequests).toBe(1);
    await expect(page.getByRole("button", { name: "Stop generating" })).not.toBeVisible();
  });

  test("answers a command approval with a button", async ({ page }) => {
    const sentBodies: unknown[] = [];
    await dataSupportPage.agents.interceptWebChatApprovalPrompt({
      answer: async (route, request) => {
        sentBodies.push(request.postDataJSON());
        await route.fulfill({
          status: 202,
          contentType: "application/json",
          body: JSON.stringify({
            id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            direction: "INBOUND",
            content: "once",
            occurred_at: "2026-09-01T08:01:00Z",
            delivery_status: "PENDING",
            cancel_requested_at: null,
            approval: null,
          }),
        });
      },
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByRole("button", { name: "Allow for session" })).toHaveCount(0);
    await page.getByRole("button", { name: "Allow once" }).click();

    await expect
      .poll(() => sentBodies)
      .toEqual([{ text: "once", thread_id: "main", approval_id: "run_1:1726051234.5" }]);
  });

  test("disables approval buttons once one is clicked", async ({ page }) => {
    let answers = 0;
    await dataSupportPage.agents.interceptWebChatApprovalPrompt({
      answer: async (route) => {
        answers += 1;
        await route.fulfill({
          status: 202,
          contentType: "application/json",
          body: JSON.stringify({
            id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            direction: "INBOUND",
            content: "once",
            occurred_at: "2026-09-01T08:01:00Z",
            delivery_status: "PENDING",
            cancel_requested_at: null,
            approval: null,
          }),
        });
      },
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await page.getByRole("button", { name: "Allow once" }).click();

    await expect(page.getByRole("button", { name: "Allow once" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Deny" })).toBeDisabled();
    await expect.poll(() => answers).toBe(1);
  });

  test("re-enables approval buttons when the answer fails to send", async ({ page }) => {
    await dataSupportPage.agents.interceptWebChatApprovalPrompt({
      answer: async (route) => {
        await route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "boom" }) });
      },
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    const failed = page.waitForResponse(
      (response) => response.request().method() === "POST" && response.status() === 500,
    );
    await page.getByRole("button", { name: "Allow once" }).click();
    await failed;

    await expect(page.getByRole("button", { name: "Allow once" })).toBeEnabled();
  });

  test("hides approval buttons from someone who cannot update the Agent", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, allowed_actions: ["agent.read", "activity.read"] },
    });
    await dataSupportPage.agents.interceptWebChatApprovalPrompt({
      answer: async (route) => route.fallback(),
      prompt: { ...mockWebChatApprovalPrompt, content: "Reply with one of: once, deny" },
    });

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);

    await expect(page.getByText("Reply with one of: once, deny")).toBeVisible();
    await expect(page.getByRole("button", { name: "Allow once" })).toHaveCount(0);
  });

  test("guides an unreachable Agent to messaging setup", async ({ page }) => {
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([]) });
    });
    await agentDetailPage.goto(MOCK_AGENT_ID);

    await expect(page.getByText("Messaging setup", { exact: true })).toBeVisible();
    await expect(page.getByText("Bring Maya to your messaging tools", { exact: true })).toBeVisible();
    await expect(page.getByText("Web chat only", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "Add messaging connection" })).toHaveAttribute(
      "href",
      /configuration\?section=channels&connect=true/,
    );

    await agentDetailPage.gotoChat(MOCK_AGENT_ID);
    await expect(page.getByText("Chat with Maya", { exact: true })).toBeVisible();
    await expect(page.getByText("Messaging setup", { exact: true })).toHaveCount(0);
    await expect(page.getByText("Experimental", { exact: true })).toHaveCount(0);

    await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=conversations`);
    await expect(page.getByText("Messaging setup", { exact: true })).toBeVisible();
  });

  test("shows error state when agent fails to load", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      status: 404,
      detail: "Agent not found",
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);

    await expect(page.getByText("We couldn't load this agent")).toBeVisible();
    await expect(page.getByText("Agent not found")).toBeVisible();
  });

  test("opens the canonical configuration page", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.configureButton().click();

    await expect(agentDetailPage.configDrawerHeading()).toBeVisible();
    await expect(
      page.getByRole("complementary").getByRole("link", { name: "Template selection", exact: true }),
    ).toBeVisible();
  });

  test("shows Pause button when agent is RUNNING", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await expect(page.getByRole("button", { name: /pause/i })).toBeVisible();
  });

  test("shows Start button when agent is STOPPED", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED" },
    });
    await agentDetailPage.goto(MOCK_AGENT_ID);

    await expect(page.getByRole("button", { name: /start/i })).toBeVisible();
    await expect(page.getByRole("button", { name: /pause/i })).not.toBeVisible();
  });

  test("Pause button stops agent and updates status", async ({ page }) => {
    await dataSupportPage.agents.interceptStopAgentRequest();
    await agentDetailPage.goto(MOCK_AGENT_ID);

    await page.getByRole("button", { name: /pause/i }).click();
    await expect(page.getByRole("button", { name: /start/i })).toBeVisible();
  });

  test("Start button starts agent and updates status", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED" },
    });
    await dataSupportPage.agents.interceptStartAgentRequest();
    await agentDetailPage.goto(MOCK_AGENT_ID);

    await page.getByRole("button", { name: /start/i }).click();
    await expect(page.getByRole("button", { name: /pause/i })).toBeVisible();
  });
});

test.describe("Agent Detail Page — Tool calls tab", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest();
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetToolCallsRequest();
    await dataSupportPage.agents.interceptGetAgentHealthRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
  });

  test("clicking the tab switches to tool calls view", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.toolCallsTab().click();

    await expect(page).toHaveURL(/tab=tool-calls/);
    await expect(page.getByRole("columnheader", { name: /tool/i })).toBeVisible();
  });

  test("renders tool calls returned by the API", async () => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.toolCallsTab().click();

    const row = agentDetailPage.toolCallRow("read");
    await expect(row).toBeVisible();
    await expect(row.getByText("Success")).toBeVisible();
    await expect(row.getByText("1.0 s")).toBeVisible();
  });

  test("shows empty state when there are no tool calls", async ({ page }) => {
    await dataSupportPage.agents.interceptGetToolCallsRequest({
      body: { page: 1, page_size: 20, total: 0, items: [] },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.toolCallsTab().click();

    await expect(page.getByText("No tool calls yet")).toBeVisible();
  });

  test("a keyboard opens a tool call's details", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.toolCallsTab().click();

    const toggle = agentDetailPage.toolCallDetailsToggle("read");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await toggle.focus();
    await page.keyboard.press("Enter");

    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByText("Arguments")).toBeVisible();
  });

  test("expanding a row reveals arguments JSON", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.toolCallsTab().click();

    await agentDetailPage.toolCallRow("read").click();

    await expect(page.getByText("Arguments")).toBeVisible();
    await expect(page.getByText(/config\.yaml/)).toBeVisible();
  });

  test("filtering by tool name shows only matching calls", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await dataSupportPage.agents.interceptGetToolCallsRequest({
      body: { page: 1, page_size: 20, total: 0, items: [] },
    });

    await agentDetailPage.toolCallsTab().click();
    await page.getByPlaceholder(/filter by tool name/i).fill("bash");

    await expect(page.getByText("No tool calls match your filters")).toBeVisible();
  });

  test("direct navigation to ?tab=tool-calls lands on the correct tab", async ({ page }) => {
    await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=tool-calls`);

    await expect(page.getByRole("columnheader", { name: /tool/i })).toBeVisible();
    await expect(agentDetailPage.toolCallRow("read")).toBeVisible();
  });

  test("status badge renders for PENDING and ERROR tool calls", async () => {
    const pendingCall = {
      ...mockToolCall,
      id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      tool_name: "bash",
      status: "PENDING",
      result: null,
      completed_at: null,
      duration_ms: null,
    };
    const errorCall = {
      ...mockToolCall,
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      tool_name: "write",
      status: "ERROR",
    };

    await dataSupportPage.agents.interceptGetToolCallsRequest({
      body: { page: 1, page_size: 20, total: 2, items: [pendingCall, errorCall] },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.toolCallsTab().click();

    await expect(agentDetailPage.toolCallRow("bash").getByText("Pending")).toBeVisible();
    await expect(agentDetailPage.toolCallRow("write").getByText("Error")).toBeVisible();
  });
});

test.describe("Agent Detail Page — running template selection", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("enables Apply & Restart when switching from the active platform version to its organization fork", async ({
    page,
  }) => {
    const dataSupportPage = new DataSupport(page);
    const platformTemplate = mockTemplates[0];
    const organizationFork = {
      ...platformTemplate,
      id: "55555555-5555-4555-8555-555555555559",
      organization_id: MOCK_ORG_ID,
      template_source: "custom",
      forked_from_platform_template_id: platformTemplate.id,
      updated_at: "2026-05-15T09:14:00Z",
    };
    const active = {
      ...platformTemplate,
      agent_id: MOCK_AGENT_ID,
      description: null,
      source_type: "platform",
      source_template_key: "general-purpose",
      source_template_version: 1,
      source_platform_template_id: null,
      source_agent_template_id: null,
      created_by_user_id: null,
      author: null,
      state: "active",
      pin_type: "shared",
      template_source: "pre-defined",
    };

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: {
        ...mockAgent,
        status: "RUNNING",
        template_key: "general-purpose",
        template_version: 1,
        allowed_actions: mockAgentAllowedActions,
      },
    });
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest({
      body: { ...mockAgentConfiguration, active },
    });
    await dataSupportPage.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 100,
        total: 2,
        items: [platformTemplate, organizationFork],
      },
    });
    await dataSupportPage.agents.interceptGetTemplateVersionsRequest({
      body: [platformTemplate, organizationFork],
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/configuration`);
    await page.getByRole("complementary").getByRole("link", { name: "Template selection", exact: true }).click();
    await page.getByRole("combobox", { name: "Template version" }).click();
    await page.getByRole("option", { name: /General Purpose.*v1.*Organization fork/ }).click();

    await expect(page.getByRole("button", { name: "Apply & Restart", exact: true })).toBeEnabled();
  });
});

test.describe("Agent Detail Page — Template tab (re-pin)", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    // Stopped agent so the re-pin controls are enabled.
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED" },
    });
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetTemplateVersionsRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptSelectAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
  });

  async function openTemplateSelection() {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.configureButton().click();
    await agentDetailPage.openSection("Template selection");
  }

  test("re-pins the agent to a browsed template + version", async ({ page }) => {
    await openTemplateSelection();
    // Pick a different lineage/version from the searchable selector.
    await page.getByRole("combobox", { name: "Template version" }).click();
    await page.getByRole("option", { name: /Scrum Master.*v1/ }).click();

    const selectPromise = page.waitForRequest(
      (req) => req.url().includes(`/agents/${MOCK_AGENT_ID}/configuration/select`) && req.method() === "POST",
    );
    await page.getByRole("button", { name: /^Apply$/i }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();
    const body = (await selectPromise).postDataJSON() as Record<string, unknown>;

    expect(body.template_key).toBe("scrum-master");
    expect(body.template_version).toBe(1);
    // No per-agent markdown is ever sent.
    expect(body.soul_md).toBeUndefined();
  });

  test("enables Apply when switching from an organization fork to its platform source", async ({ page }) => {
    const duplicateQueryWarnings: string[] = [];
    page.on("console", (message) => {
      if (message.text().includes("Duplicate Queries found")) {
        duplicateQueryWarnings.push(message.text());
      }
    });

    const platformTemplate = mockTemplates[0];
    const organizationFork = {
      ...platformTemplate,
      id: "55555555-5555-4555-8555-555555555559",
      organization_id: MOCK_ORG_ID,
      template_source: "custom",
      forked_from_platform_template_id: platformTemplate.id,
      updated_at: "2026-05-15T09:14:00Z",
    };
    const active = {
      ...mockAgentConfiguration.active,
      id: organizationFork.id,
      template_key: "general-purpose",
      template_name: "General Purpose",
      template_source: "custom",
      source_type: "organization",
      source_template_key: "general-purpose",
      source_template_version: 1,
      source_platform_template_id: platformTemplate.id,
      source_agent_template_id: organizationFork.id,
    };

    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", template_key: "general-purpose", template_version: 1 },
    });
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest({
      body: { ...mockAgentConfiguration, active },
    });
    await dataSupportPage.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 2,
        items: [platformTemplate, organizationFork],
      },
    });
    await dataSupportPage.agents.interceptGetTemplateVersionsRequest({
      body: [platformTemplate, organizationFork],
    });

    await openTemplateSelection();
    await page.getByRole("combobox", { name: "Template version" }).click();
    await page.getByRole("option", { name: /General Purpose.*v1.*Built-in platform/ }).click();

    expect(duplicateQueryWarnings).toHaveLength(0);
    await expect(page.getByRole("button", { name: "Apply", exact: true })).toBeEnabled();
  });

  test("shows Required skills section when re-pinning to template with required skills", async ({ page }) => {
    await dataSupportPage.agents.interceptGetTemplateVersionsRequest({
      body: mockVersionsForKey("scrum-master").map((v) => ({
        ...v,
        required_skills: [
          {
            id: MOCK_PLATFORM_SKILL_ID,
            name: "github",
            source: "aai_cli",
            required_providers: ["github"],
            tools_pointer: null,
            required: true,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
      })),
    });

    await openTemplateSelection();
    await page.getByRole("combobox", { name: "Template version" }).click();
    await page.getByRole("option", { name: /Scrum Master.*v2/ }).click();

    await expect(page.getByText("Required skills", { exact: true }).first()).toBeVisible();
    await expect(page.getByText(mockPlatformSkill.name, { exact: true })).toBeVisible();
    await expect(page.getByTitle(/Providers: github/)).toBeVisible();
  });

  test("Apply is disabled when required skills are missing", async ({ page }) => {
    await dataSupportPage.agents.interceptGetTemplateVersionsRequest({
      body: mockVersionsForKey("scrum-master").map((v) => ({
        ...v,
        required_skills: [
          {
            id: MOCK_PLATFORM_SKILL_ID,
            name: "github",
            source: "aai_cli",
            required_providers: ["github"],
            tools_pointer: null,
            required: true,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
      })),
    });

    await openTemplateSelection();
    await page.getByRole("combobox", { name: "Template version" }).click();
    await page.getByRole("option", { name: /Scrum Master.*v2/ }).click();

    await expect(page.getByRole("button", { name: /^Apply$/i })).toBeDisabled();
  });

  test("Apply remains disabled until required skills are assigned", async ({ page }) => {
    await dataSupportPage.agents.interceptGetTemplateVersionsRequest({
      body: mockVersionsForKey("scrum-master").map((v) => ({
        ...v,
        required_skills: [
          {
            id: MOCK_PLATFORM_SKILL_ID,
            name: "github",
            source: "aai_cli",
            required_providers: ["github"],
            tools_pointer: null,
            required: true,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
      })),
    });

    await openTemplateSelection();
    await page.getByRole("combobox", { name: "Template version" }).click();
    await page.getByRole("option", { name: /Scrum Master.*v2/ }).click();

    await expect(page.getByRole("button", { name: /^Apply$/i })).toBeDisabled();
  });
});

test.describe("Agent Detail Page — Channels tab", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let connectionDetailPage: CommunicationConnectionDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    connectionDetailPage = new CommunicationConnectionDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED" },
    });
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
    await dataSupportPage.communicationConnections.interceptChannelsRequests({ agentId: MOCK_AGENT_ID });
  });

  async function openMessaging() {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.configureButton().click();
    await agentDetailPage.openConfigurationSection("Messaging");
  }

  for (const existing of ["none", "agentbarn_telegram", "telegram", "disabled-telegram"] as const) {
    test(`Telegram picker respects ${existing} and reserves Agent Barn Telegram for ready-made setup`, async ({
      page,
    }) => {
      await page.route("**/api/v1/organizations/*/communication-platforms", (route) =>
        route.fulfill({
          json: [
            ...mockCommunicationPlatforms,
            {
              ...mockCommunicationPlatforms[2],
              key: "agentbarn_telegram",
              display_name: "Agent Barn Telegram",
              credentials_schema: { type: "object", properties: {} },
            },
          ],
        }),
      );
      await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, (route) =>
        route.fulfill({
          json:
            existing === "none"
              ? []
              : [
                  {
                    ...mockCommunicationConnection,
                    platform_key: existing === "disabled-telegram" ? "telegram" : existing,
                    enabled: existing !== "disabled-telegram",
                  },
                ],
        }),
      );
      await openMessaging();
      await agentDetailPage.addConnectionButton().click();
      await expect(agentDetailPage.selectPlatformButton("Slack")).toBeVisible();
      await expect(agentDetailPage.selectPlatformButton("Agent Barn Telegram")).toHaveCount(0);
      if (existing === "none") await expect(agentDetailPage.selectPlatformButton("Telegram")).toBeVisible();
      else await expect(agentDetailPage.selectPlatformButton("Telegram")).toHaveCount(0);
    });
  }

  test("lists Connection identity and health independently of the Agent runtime", async () => {
    await openMessaging();
    await expect(agentDetailPage.connectionIdentity("validation-skipped")).toBeVisible();
    await expect(agentDetailPage.connectionProviderStatus("Connected")).toBeVisible();
  });

  test("shows a selectable webhook URL and copies it", async ({ page, context }) => {
    const webhookUrl = "https://api.example.test/communications/v1/webhooks/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([
          {
            ...mockCommunicationConnection,
            platform_key: "teams",
            display_name: "Microsoft Teams",
            webhook_url: webhookUrl,
          },
        ]),
      });
    });
    await openMessaging();

    const webhookInput = page.getByRole("textbox", { name: "Webhook URL" });
    await expect(webhookInput).toHaveValue(webhookUrl);
    await expect(webhookInput).toHaveAttribute("readonly", "");
    const copyWebhook = page.getByRole("button", { name: "Copy webhook URL" });
    await copyWebhook.click();
    await expect(copyWebhook).toHaveAttribute("title", "Webhook URL copied");
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(webhookUrl);
  });

  test("builds the recommended install link on demand for a Discord Connection", async ({ page }) => {
    await openMessaging();
    const installUrl =
      "https://discord.com/oauth2/authorize?client_id=123456789012345678&scope=bot%20applications.commands&permissions=274878286912";
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections/${COMMUNICATION_CONNECTION_ID}/install-link`,
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ url: installUrl }),
        });
      },
    );

    await expect(agentDetailPage.getInstallLinkButton()).toBeVisible();
    await agentDetailPage.getInstallLinkButton().click();

    const installLink = agentDetailPage.installBotServerLink();
    await expect(installLink).toBeVisible();
    await expect(installLink).toHaveAttribute("href", installUrl);
  });

  test("hides the install link action when the platform provides none", async ({ page }) => {
    await serveSavedSlackConnection(page);

    await expect(agentDetailPage.getInstallLinkButton()).toHaveCount(0);
  });

  test("shows a redacted provider error at full width", async () => {
    await openMessaging();
    const providerError = agentDetailPage.providerErrorAlert();
    const errorMessage = agentDetailPage.providerErrorMessage();
    await expect(errorMessage).toHaveText(SAFE_PROVIDER_ERROR);
    expect(
      await errorMessage.evaluate((element) => getComputedStyle(element).getPropertyValue("-webkit-line-clamp")),
    ).toBe("none");
    expect(await providerError.evaluate((element) => getComputedStyle(element).maxWidth)).toBe("none");
    const widths = await providerError.evaluate((element) => ({
      alert: element.getBoundingClientRect().width,
      content: element.parentElement?.getBoundingClientRect().width ?? 0,
    }));
    expect(widths.alert).toBeCloseTo(widths.content, 0);
  });

  test("shows native delivery history and lets an operator copy an error", async ({ context }) => {
    await openMessaging();
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    // Delivery transitions are the primary activity surface. Connection
    // failures are explained inline from the diagnostics read model.
    const initialDeliveryRequest = connectionDetailPage.waitForJournalRequest("delivery");
    const journalRequests = connectionDetailPage.startJournalRequestCapture();
    await agentDetailPage.connectionDetailsLink().click();
    const deliveryRequest = await initialDeliveryRequest;
    journalRequests.stop();
    expect(journalRequests.urls.some((url) => url.includes("kind=connection"))).toBe(false);
    const deliveryWindow = new URL(deliveryRequest.url()).searchParams;
    expect(deliveryWindow.get("since")).toBe("2025-12-31T00:00:00Z");
    expect(deliveryWindow.get("until")).toBe("2026-01-01T00:00:00Z");

    await expect(connectionDetailPage.summaryMetric("Provider connectivity")).toBeVisible();
    await expect(connectionDetailPage.summaryMetric("End-to-end delivery")).toBeVisible();
    // AF-273 acceptance criteria: the diagnostics view exposes a pipeline
    // summary and the latest transitions (delivery and connection-scoped) from
    // the summary read model — no separate kind=connection journal request.
    await expect(connectionDetailPage.pipelineSummary()).toBeVisible();
    await expect(connectionDetailPage.pipelineStage("providerObserved")).toContainText("2");
    await expect(connectionDetailPage.pipelineStage("providerDelivered")).toContainText("2");
    await expect(connectionDetailPage.latestTransitionsPanel()).toBeVisible();
    await expect(connectionDetailPage.latestTransitionRow("provider_delivered")).toContainText("Provider Delivered");
    await expect(connectionDetailPage.latestTransitionRow("connection_connected")).toContainText("Connection");
    // A refused sender is named for what happened, not by the stored `user_denied`.
    await expect(connectionDetailPage.latestTransitionRow("policy_rejected")).toContainText("Sender Not Allowed");
    await expect(connectionDetailPage.summaryMetric("Health signals")).toBeVisible();
    await expect(connectionDetailPage.summaryMetric("Connection health")).toBeVisible();
    await expect(connectionDetailPage.summaryMetric("Recent incidents")).toBeVisible();
    await expect(connectionDetailPage.connectionHealthSummary()).toBeVisible();
    await expect(connectionDetailPage.summaryMetric("Consecutive delivery failures")).toBeVisible();
    await expect(connectionDetailPage.summaryMetric("Delivery success rate")).toBeVisible();
    await expect(connectionDetailPage.summaryMetric("Recent failures")).toBeVisible();
    await expect(connectionDetailPage.recentFailureCards()).toHaveCount(1);
    const failureCard = connectionDetailPage.recentFailureCard();
    await expect(failureCard).toContainText("×2");
    await expect(failureCard).toContainText(SAFE_PROVIDER_ERROR);
    await expect(connectionDetailPage.failureDetailsToggle()).toHaveText("Show details");
    await connectionDetailPage.failureDetailsToggle().click();
    await expect(failureCard).toContainText("Error details");
    await expect(failureCard).toContainText("provider_error");
    await expect(failureCard).toContainText(COMMUNICATION_DELIVERY_ID);
    await expect(failureCard).toContainText("HTTP status");
    await expect(failureCard).toContainText(String(SAFE_ERROR_DETAILS.http_status));
    await expect(failureCard).toContainText(SAFE_ERROR_DETAILS.provider_code);
    await expect(failureCard).toContainText("Retryable");
    await expect(failureCard).toContainText("Yes");
    await expect(failureCard).toContainText(SAFE_ERROR_DETAILS.request_id);
    await expect(failureCard).not.toContainText("Occurrences");
    await expect(connectionDetailPage.failureDetailsToggle()).toHaveText("Hide details");
    await expect(connectionDetailPage.deliveryEventCount(1)).toBeVisible();
    const deliveryRow = connectionDetailPage.deliveryTransitionRow(/provider delivered/i);
    await expect(deliveryRow).toContainText("Outbound");
    await expect(deliveryRow).not.toContainText(/dead lettered/i);
    await deliveryRow.click();
    await expect(connectionDetailPage.deliveryTiming()).toBeVisible();
    await expect(connectionDetailPage.waitBeforeAttempt()).toBeVisible();
    const copyError = connectionDetailPage.copyErrorButton("provider delivered");
    await expect(copyError).toBeVisible();
    await copyError.click();
    await expect(copyError).toHaveText("Copied");
    expect(await connectionDetailPage.readClipboard()).toBe("provider_error: " + SAFE_PROVIDER_ERROR);

    const failedOnlyRequest = connectionDetailPage.waitForFailedOnlyRequest();
    await connectionDetailPage.failedOnlyCheckbox().check();
    await failedOnlyRequest;

    await connectionDetailPage.failedOnlyCheckbox().uncheck();

    await expect(connectionDetailPage.reconnectButton()).toHaveCount(0);
    await expect(connectionDetailPage.nativeRecoveryGuidance()).toBeVisible();
  });

  for (const recovery of [
    { name: "native transport", transport: "native", recovery_actions: [], canRetry: false },
    {
      name: "gateway without a provider session",
      transport: "gateway",
      recovery_actions: ["retry_delivery"],
      canRetry: true,
    },
    {
      name: "an older API without recovery metadata",
      transport: undefined,
      recovery_actions: undefined,
      canRetry: false,
    },
  ]) {
    test(`keeps historical deliveries readable with supported recovery for ${recovery.name}`, async () => {
      await dataSupportPage.communicationConnections.interceptChannelsRequests({
        agentId: MOCK_AGENT_ID,
        connection: { transport: recovery.transport, recovery_actions: recovery.recovery_actions },
        deliveryJournal: mockDeadLetteredCommunicationDeliveryJournalPage,
      });
      await connectionDetailPage.goto(MOCK_AGENT_ID, COMMUNICATION_CONNECTION_ID);

      await expect(connectionDetailPage.pipelineSummary()).toBeVisible();
      await expect(connectionDetailPage.reconnectButton()).toHaveCount(0);
      if (recovery.transport === "native") {
        await expect(connectionDetailPage.nativeRecoveryGuidance()).toBeVisible();
      }
      await connectionDetailPage.deliveryTransitionRow(/dead lettered/i).click();
      await expect(connectionDetailPage.retryDeliveryButton()).toHaveCount(recovery.canRetry ? 1 : 0);

      await connectionDetailPage.deliveryTimelineButton().click();
      await expect(connectionDetailPage.timelineStage("reply queued")).toBeVisible();
      await expect(connectionDetailPage.timelineStage("provider delivered")).toBeVisible();
    });
  }

  test("drills down into a Delivery's full lifecycle from a transition row", async () => {
    await openMessaging();
    await agentDetailPage.connectionDetailsLink().click();
    await connectionDetailPage.deliveryTransitionRow(/provider delivered/i).click();

    const lifecycleRequest = connectionDetailPage.waitForDeliveryLifecycleRequest(COMMUNICATION_DELIVERY_ID);
    const lifecyclePageTwoRequest = connectionDetailPage.waitForDeliveryLifecyclePageRequest(
      COMMUNICATION_DELIVERY_ID,
      2,
    );
    await connectionDetailPage.deliveryTimelineButton().click();
    await lifecycleRequest;
    await lifecyclePageTwoRequest;

    await expect(connectionDetailPage.summaryMetric("Delivery timeline")).toBeVisible();
    await expect(connectionDetailPage.timelineStage("reply queued")).toBeVisible();
    await expect(connectionDetailPage.timelineStage("provider delivered")).toBeVisible();
    await expect(connectionDetailPage.timelineStage("recovered")).toBeVisible();
  });

  test("edits Connection name and plugin settings without resending credentials", async () => {
    await openMessaging();
    await agentDetailPage.editConnectionButton("Customer Discord").click();
    await agentDetailPage.connectionNameInput().fill("Renamed Discord");
    // Array settings are chip inputs: clear the existing channel, then add the new ID.
    await agentDetailPage.removeArraySettingChip("channel-one").click();
    await agentDetailPage.connectionSettingsInput("Allowed channels").fill("channel-updated");
    const update = agentDetailPage.waitForConnectionMutation("PATCH");
    await agentDetailPage.saveConnectionButton().click();
    expect((await update).postDataJSON()).toEqual({
      revision: 3,
      display_name: "Renamed Discord",
      settings: { allowed_channel_ids: ["channel-updated"] },
    });
  });

  test("copies the Slack manifest with the Agent name and description", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, name: "Maya Smith" },
    });
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest({
      body: {
        ...mockAgentConfiguration,
        active: {
          ...mockAgentConfiguration.active,
          description: "Onboards and offboards people",
        },
      },
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    });
    await openMessaging();
    await agentDetailPage.addConnectionButton().click();
    await agentDetailPage.selectPlatformButton("Slack").click();

    const hint = agentDetailPage.setupHint(/Create credentials/);
    await expect(hint).toBeVisible();
    await expect(page.getByRole("heading", { name: "Create a Slack app" })).toBeVisible();
    await expect(page.getByText("connections:write", { exact: true })).toBeVisible();
    await expect(page.getByText("xapp-", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "Slack app management" })).toHaveAttribute(
      "href",
      "https://api.slack.com/apps",
    );
    const copyManifest = page.getByRole("button", { name: "Copy Slack manifest" });
    await expect(copyManifest).toBeVisible();
    await copyManifest.click();
    await expect(page.getByText("Slack manifest copied", { exact: true })).toBeVisible();
    const copiedManifest = JSON.parse(await page.evaluate(() => navigator.clipboard.readText())) as {
      display_information: { name: string; description: string };
      features: {
        bot_user: { display_name: string };
        app_home: { messages_tab_enabled: boolean; messages_tab_read_only_enabled: boolean };
        slash_commands?: unknown;
      };
      oauth_config: { scopes: { bot: string[] } };
    };
    // Slack gives a slash command to only one app per workspace, so Agents' apps declare none:
    // a person links their Slack account by asking the Agent.
    expect(copiedManifest.features.slash_commands).toBeUndefined();
    expect(copiedManifest.oauth_config.scopes.bot).not.toContain("commands");
    expect(copiedManifest.features.app_home.messages_tab_enabled).toBe(true);
    expect(copiedManifest.features.app_home.messages_tab_read_only_enabled).toBe(false);
    expect(copiedManifest.display_information.name).toBe("Maya Smith");
    expect(copiedManifest.display_information.description).toBe("Onboards and offboards people");
    expect(copiedManifest.features.bot_user.display_name).toBe("maya-smith");

    await agentDetailPage.selectPlatformButton("Discord").click();
    const discordHint = agentDetailPage.setupHint(/Invite the bot/);
    await expect(discordHint).toBeVisible();
    await expect(page.getByRole("heading", { name: "Create a bot" })).toBeVisible();
    await expect(page.getByText("Read Message History", { exact: true })).toBeVisible();

    await agentDetailPage.selectPlatformButton("Telegram").click();
    const telegramHint = agentDetailPage.setupHint(/@BotFather/);
    await expect(telegramHint).toBeVisible();
    await expect(telegramHint).toContainText("getUpdates");
    await expect(telegramHint).toContainText("/setprivacy");
    await expect(telegramHint).toContainText("webhook");
  });

  test("encodes a Unicode Agent name in the Slack bot display name", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, name: "山田太郎" },
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    });
    await openMessaging();
    await agentDetailPage.addConnectionButton().click();
    await agentDetailPage.selectPlatformButton("Slack").click();

    const copyManifest = page.getByRole("button", { name: "Copy Slack manifest" });
    await copyManifest.click();
    await expect(page.getByText("Slack manifest copied", { exact: true })).toBeVisible();
    const copiedManifest = JSON.parse(await page.evaluate(() => navigator.clipboard.readText())) as {
      display_information: { name: string };
      features: { bot_user: { display_name: string } };
    };
    expect(copiedManifest.display_information.name).toBe("山田太郎");
    expect(copiedManifest.features.bot_user.display_name).toBe("agent-5c71-7530-592a-90ce");
  });

  test("trims and bounds the Slack manifest to Slack's field limits", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, name: `  ${"A".repeat(34)} ${"b".repeat(60)}  ` },
    });
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest({
      body: {
        ...mockAgentConfiguration,
        active: { ...mockAgentConfiguration.active, description: `${"d".repeat(139)} ${"e".repeat(20)}` },
      },
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    });
    await openMessaging();
    await agentDetailPage.addConnectionButton().click();
    await agentDetailPage.selectPlatformButton("Slack").click();

    await page.getByRole("button", { name: "Copy Slack manifest" }).click();
    await expect(page.getByText("Slack manifest copied", { exact: true })).toBeVisible();
    const copiedManifest = JSON.parse(await page.evaluate(() => navigator.clipboard.readText())) as {
      display_information: { name: string; description: string };
      features: { bot_user: { display_name: string } };
    };
    // 34 "A"s + the space is 35 characters; the trailing space is trimmed off.
    expect(copiedManifest.display_information.name).toBe("A".repeat(34));
    expect(copiedManifest.display_information.description).toBe("d".repeat(139));
    expect(copiedManifest.features.bot_user.display_name).toBe(`${"a".repeat(34)}-${"b".repeat(45)}`);
  });

  /** A saved Slack Connection, served in place of the default Discord one. */
  const savedSlackConnection = {
    ...mockCommunicationConnection,
    platform_key: "slack",
    display_name: "Team Slack",
    settings: { channel_ids: ["C1"], dm_user_ids: [] },
  };

  async function serveSavedSlackConnection(page: Page, overrides: Partial<typeof savedSlackConnection> = {}) {
    // Registered after the shared intercepts, and the last matching route wins.
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([{ ...savedSlackConnection, ...overrides }]),
      });
    });
    await openMessaging();
  }

  test("hides platforms that already have a Connection from the chooser", async ({ page }) => {
    await serveSavedSlackConnection(page);

    await agentDetailPage.addConnectionButton().click();

    await expect(agentDetailPage.selectPlatformButton("Slack")).toHaveCount(0);
    await expect(agentDetailPage.selectPlatformButton("Discord")).toBeVisible();
  });

  test("configures a scheduled default through the Connection editor", async ({ page }) => {
    await serveSavedSlackConnection(page);
    await agentDetailPage.editConnectionButton("Team Slack").click();
    await expect(page.getByLabel("Default thread or topic (optional)", { exact: true })).toHaveCount(0);
    await agentDetailPage.defaultDeliveryToggle().check();
    await agentDetailPage.defaultDestinationBrowse().click();
    await agentDetailPage.directoryPickerOption(/#general/).click();
    await agentDetailPage.directoryPickerConfirmButton().click();
    await expect(agentDetailPage.defaultDestinationChip("#general")).toBeVisible();
    const update = agentDetailPage.waitForConnectionMutation("PATCH");
    await agentDetailPage.saveConnectionButton().click();
    const payload = (await update).postDataJSON();
    expect(payload).toMatchObject({
      settings: {
        default_delivery_target: { kind: "channel", recipient: "channel-one" },
      },
    });
    expect(payload.settings.default_delivery_target).not.toHaveProperty("thread_id");
  });

  test("restarts a running Agent to apply a change to a Connection its runtime runs", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, agent_type: "hermes", native_platform_keys: [] },
    });
    await dataSupportPage.agents.interceptStopAgentRequest();
    await dataSupportPage.agents.interceptStartAgentRequest();
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections/*`, async (route) => {
      if (route.request().method() !== "PATCH") return route.fallback();
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(savedSlackConnection) });
    });
    const calls: string[] = [];
    page.on("request", (request) => {
      const url = request.url();
      if (request.method() === "POST" && /\/(stop|start)$/.test(url))
        calls.push(url.endsWith("/stop") ? "stop" : "start");
      if (request.method() === "PATCH" && url.includes("/connections/")) calls.push("update");
    });
    await serveSavedSlackConnection(page, { transport: "native", recovery_actions: [] });

    await agentDetailPage.editConnectionButton("Team Slack").click();
    await expect(agentDetailPage.saveConnectionButton()).toHaveCount(0);
    await page.getByRole("button", { name: "Save & Restart", exact: true }).click();

    const dialog = page.getByRole("dialog", { name: "Apply changes and restart the Agent?" });
    await expect(dialog).toBeVisible();
    expect(calls).toEqual([]);
    await dialog.getByRole("button", { name: "Save & Restart", exact: true }).click();

    await expect(dialog).toBeHidden();
    expect(calls).toEqual(["stop", "update", "start"]);
  });

  test("requires lifecycle permission to apply a native Connection change using server ownership", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: {
        ...mockAgent,
        status: "RUNNING",
        native_platform_keys: [],
        allowed_actions: mockAgentAllowedActions.filter((action) => action !== "agent.lifecycle.manage"),
      },
    });
    await serveSavedSlackConnection(page, { transport: "native", recovery_actions: [] });
    await agentDetailPage.editConnectionButton("Team Slack").click();

    await expect(page.getByRole("button", { name: "Save & Restart", exact: true })).toBeDisabled();
  });

  test("browses a saved Connection's own directory when editing it", async ({ page }) => {
    await serveSavedSlackConnection(page);
    await agentDetailPage.editConnectionButton("Team Slack").click();

    await agentDetailPage.browseDirectoryButton("Allowed channels").click();

    // Names come from the saved Connection's own directory; the field still stores IDs.
    await agentDetailPage.directoryPickerOption(/#general/).click();
    await agentDetailPage.directoryPickerConfirmButton().click();
    await expect(agentDetailPage.directoryPicker()).toBeHidden();
    await expect(page.getByRole("button", { name: "Remove #general", exact: true })).toBeVisible();
  });

  test("browses Slack channels for listen-in channels", async ({ page }) => {
    await serveSavedSlackConnection(page);
    await agentDetailPage.editConnectionButton("Team Slack").click();

    await agentDetailPage.browseDirectoryButton("Listen-in channels").click();

    await agentDetailPage.directoryPickerOption(/#general/).click();
    await agentDetailPage.directoryPickerConfirmButton().click();
    await expect(agentDetailPage.directoryPicker()).toBeHidden();
    await expect(page.getByRole("button", { name: "Remove #general", exact: true })).toBeVisible();
  });

  test("shows an actionable directory error without exposing server details", async ({ page }) => {
    await serveSavedSlackConnection(page);
    await page.route("**/directory/channels*", async (route) => {
      await route.fulfill({
        status: 400,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Provider denied the requested operation (missing_scope)" }),
      });
    });

    await agentDetailPage.editConnectionButton("Team Slack").click();
    await agentDetailPage.browseDirectoryButton("Allowed channels").click();

    await expect(agentDetailPage.directoryPicker()).toContainText(
      "Could not load channels. Check the Connection's permissions and try again.",
    );
    await expect(agentDetailPage.directoryPicker()).not.toContainText("missing_scope");
  });

  test("browses the Slack workspace to fill channel IDs from names", async ({ page }) => {
    await openMessaging();
    await agentDetailPage.addConnectionButton().click();
    await agentDetailPage.selectPlatformButton("Slack").click();

    // Browsing needs both tokens, so it stays disabled until the credentials are typed.
    const browse = agentDetailPage.browseDirectoryButton("Allowed channels");
    await expect(browse).toBeDisabled();
    await expect(page.getByText("Add the bot token and app-level token above to browse.").first()).toBeVisible();

    await agentDetailPage.credentialInput("Bot token").fill("xoxb-token");
    await agentDetailPage.credentialInput("App-level token").fill("xapp-token");

    const preview = page.waitForRequest(
      (request) => request.method() === "POST" && request.url().includes("/connection-directory-preview"),
    );
    await browse.click();
    expect((await preview).postDataJSON()).toMatchObject({
      platform_key: "slack",
      credentials: { bot_token: "xoxb-token", app_token: "xapp-token" },
    });

    // The picker searches names, but only the underlying platform IDs are stored.
    await agentDetailPage.directoryPickerSearch("Search channels…").fill("ops");
    await agentDetailPage.directoryPickerOption(/#ops/).click();
    await agentDetailPage.directoryPickerConfirmButton().click();
    await expect(agentDetailPage.directoryPicker()).toBeHidden();
    await expect(page.getByRole("button", { name: "Remove #ops", exact: true })).toBeVisible();

    const create = agentDetailPage.waitForConnectionMutation("POST");
    await agentDetailPage.connectPlatformButton("Slack").click();
    expect((await create).postDataJSON()).toEqual({
      platform_key: "slack",
      display_name: "Slack",
      enabled: true,
      settings: { channel_ids: ["C1"], bot_policy: "open" },
      credentials: { bot_token: "xoxb-token", app_token: "xapp-token" },
    });
  });

  async function openAddConnection(agent: Record<string, unknown>) {
    await dataSupportPage.agents.interceptGetAgentRequest({ body: { ...mockAgent, ...agent } });
    await openMessaging();
    await agentDetailPage.addConnectionButton().click();
  }

  test("connects a Custom Slack server as a Slack Connection on a Hermes Agent", async ({ page }) => {
    await openAddConnection({ agent_type: "hermes" });
    await agentDetailPage.selectPlatformButton("Custom Slack").click();

    // Slack-app steps and the manifest belong to slack.com only.
    await expect(page.getByRole("heading", { name: "Create a Slack app" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Copy Slack manifest" })).toHaveCount(0);
    await expect(page.getByText(/Ask the chat's administrator/)).toBeVisible();
    await expect(page.getByText("Starts with xoxb-. Issued by the chat's administrator.")).toBeVisible();
    await expect(page.getByLabel("Custom Slack server", { exact: true })).toHaveCount(0);

    await agentDetailPage.credentialInput("Bot token").fill("xoxb-custom");
    await agentDetailPage.credentialInput("App-level token").fill("xapp-custom");
    const connect = agentDetailPage.connectPlatformButton("Custom Slack");
    await expect(connect).toBeDisabled();

    // Without the address, a directory preview would carry these tokens to slack.com.
    await page.getByText("same as Slack ›").click();
    const browse = agentDetailPage.browseDirectoryButton("Allowed channels");
    await expect(browse).toBeDisabled();
    await expect(page.getByText("Add the server address and both tokens above to browse.").first()).toBeVisible();

    await page.getByLabel(/Server address/).fill("https://chat.example.com/slack/api/");
    const preview = page.waitForRequest(
      (request) => request.method() === "POST" && request.url().includes("/connection-directory-preview"),
    );
    await browse.click();
    expect((await preview).postDataJSON()).toMatchObject({
      platform_key: "slack",
      settings: { api_url: "https://chat.example.com/slack/api/" },
    });
    await agentDetailPage.directoryPickerOption(/#ops/).click();
    await agentDetailPage.directoryPickerConfirmButton().click();

    const create = agentDetailPage.waitForConnectionMutation("POST");
    await connect.click();
    expect((await create).postDataJSON()).toEqual({
      platform_key: "slack",
      display_name: "Custom Slack",
      enabled: true,
      settings: { api_url: "https://chat.example.com/slack/api/", channel_ids: ["C1"], bot_policy: "open" },
      credentials: { bot_token: "xoxb-custom", app_token: "xapp-custom" },
    });
  });

  test("keeps the plain Slack form free of a server address", async ({ page }) => {
    await openAddConnection({ agent_type: "hermes" });
    await agentDetailPage.selectPlatformButton("Slack").click();

    await expect(page.getByRole("button", { name: "Copy Slack manifest" })).toBeVisible();
    await expect(page.getByLabel(/Server address/)).toHaveCount(0);
    await expect(page.getByLabel("Custom Slack server", { exact: true })).toHaveCount(0);
  });

  test("offers Custom Slack only to a Hermes Agent's own runtime", async () => {
    await openAddConnection({ agent_type: "openclaw" });
    await expect(agentDetailPage.selectPlatformButton("Slack")).toBeVisible();
    await expect(agentDetailPage.selectPlatformButton("Custom Slack")).toHaveCount(0);

    await openAddConnection({ agent_type: "hermes", parent_agent_id: "00000000-0000-4000-8000-0000000000b1" });
    await expect(agentDetailPage.selectPlatformButton("Custom Slack")).toHaveCount(0);
  });

  test("saves Bot access and Allowed bots on a Hermes Agent's Slack Connection", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, agent_type: "hermes", status: "STOPPED" },
    });
    await serveSavedSlackConnection(page);

    await agentDetailPage.editConnectionButton("Team Slack").click();
    await expect(page.getByRole("combobox", { name: "Bot access" })).toContainText("Open");
    await page.getByRole("combobox", { name: "Bot access" }).click();
    await page.getByRole("option", { name: "Allowlist", exact: true }).click();
    await agentDetailPage.connectionSettingsInput("Allowed bots").fill("U0BOT1");
    await agentDetailPage.connectionSettingsInput("Allowed bots").press("Enter");
    const update = agentDetailPage.waitForConnectionMutation("PATCH");
    await agentDetailPage.saveConnectionButton().click();
    expect((await update).postDataJSON()).toMatchObject({
      settings: { bot_policy: "allowlist", allowed_bot_ids: ["U0BOT1"] },
    });
  });

  async function chooseBotAccess(page: Page, policy: "Off" | "Open" | "Allowlist") {
    await page.getByRole("combobox", { name: "Bot access" }).click();
    await page.getByRole("option", { name: policy, exact: true }).click();
  }

  async function pickTheOnlyBot(page: Page) {
    await agentDetailPage.browseDirectoryButton("Allowed bots").click();
    await expect(agentDetailPage.directoryPickerOption(/Security Scanner/)).toBeVisible();
    await expect(agentDetailPage.directoryPickerOption(/Aria/)).toHaveCount(0);
    await agentDetailPage.directoryPickerOption(/Security Scanner/).click();
    await agentDetailPage.directoryPickerConfirmButton().click();
    await expect(page.getByRole("button", { name: "Remove Security Scanner", exact: true })).toBeVisible();
  }

  test("browses bots for Allowed bots on a saved Slack Connection", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, agent_type: "hermes", status: "STOPPED" },
    });
    await serveSavedSlackConnection(page);

    await agentDetailPage.editConnectionButton("Team Slack").click();
    await chooseBotAccess(page, "Allowlist");
    await pickTheOnlyBot(page);
    const update = agentDetailPage.waitForConnectionMutation("PATCH");
    await agentDetailPage.saveConnectionButton().click();
    expect((await update).postDataJSON()).toMatchObject({
      settings: { bot_policy: "allowlist", allowed_bot_ids: ["U0BOT1"] },
    });
  });

  test("browses bots for Allowed bots before a Slack Connection is saved", async ({ page }) => {
    await openAddConnection({ agent_type: "hermes", status: "STOPPED" });
    await agentDetailPage.selectPlatformButton("Slack").click();
    await chooseBotAccess(page, "Allowlist");
    await expect(agentDetailPage.browseDirectoryButton("Allowed bots")).toBeDisabled();

    await agentDetailPage.credentialInput("Bot token").fill("xoxb-token");
    await agentDetailPage.credentialInput("App-level token").fill("xapp-token");
    await pickTheOnlyBot(page);
    const create = agentDetailPage.waitForConnectionMutation("POST");
    await agentDetailPage.connectPlatformButton("Slack").click();
    expect((await create).postDataJSON()).toMatchObject({
      settings: { bot_policy: "allowlist", allowed_bot_ids: ["U0BOT1"] },
    });
  });

  test("shows Allowed bots only while Bot access is Allowlist, keeping a saved list", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, agent_type: "hermes", status: "STOPPED" },
    });
    const settings = { ...savedSlackConnection.settings, allowed_bot_ids: ["U0BOT1"] };
    await serveSavedSlackConnection(page, { settings });

    await agentDetailPage.editConnectionButton("Team Slack").click();
    await expect(page.getByRole("combobox", { name: "Bot access" })).toContainText("Open");
    await expect(agentDetailPage.connectionSettingsInput("Allowed bots")).toHaveCount(0);
    await chooseBotAccess(page, "Allowlist");
    await expect(agentDetailPage.connectionSettingsInput("Allowed bots")).toBeVisible();
    await chooseBotAccess(page, "Open");
    await expect(agentDetailPage.connectionSettingsInput("Allowed bots")).toHaveCount(0);
    const update = agentDetailPage.waitForConnectionMutation("PATCH");
    await agentDetailPage.saveConnectionButton().click();
    expect((await update).postDataJSON()).toMatchObject({
      settings: { bot_policy: "open", allowed_bot_ids: ["U0BOT1"] },
    });
  });

  test("offers Bot access to every Agent and Bot, and Allowed bots under Allowlist", async ({ page }) => {
    for (const agent of [
      { agent_type: "hermes" },
      { agent_type: "openclaw" },
      { agent_type: "hermes", parent_agent_id: "00000000-0000-4000-8000-0000000000b1" },
      { agent_type: "openclaw", parent_agent_id: "00000000-0000-4000-8000-0000000000b1" },
    ]) {
      await openAddConnection(agent);
      await agentDetailPage.selectPlatformButton("Slack").click();
      await expect(agentDetailPage.connectionSettingsInput("Allowed channels")).toBeVisible();
      await expect(page.getByRole("combobox", { name: "Bot access" })).toHaveCount(1);
      await expect(agentDetailPage.connectionSettingsInput("Allowed bots")).toHaveCount(0);
      await chooseBotAccess(page, "Allowlist");
      await expect(agentDetailPage.connectionSettingsInput("Allowed bots")).toHaveCount(1);
    }
  });

  test("labels and edits a saved Custom Slack Connection by its server", async ({ page }) => {
    const settings = { ...savedSlackConnection.settings, api_url: "https://chat.example.com/slack/api/" };
    await serveSavedSlackConnection(page, { display_name: "Chatty", settings });

    await expect(page.getByText("chat.example.com", { exact: true })).toBeVisible();
    await expect(page.getByText("Custom Slack", { exact: true })).toBeVisible();

    await agentDetailPage.editConnectionButton("Chatty").click();
    await expect(page.getByRole("button", { name: "Copy Slack manifest" })).toHaveCount(0);
    const address = page.getByLabel(/Server address/);
    await expect(address).toHaveValue("https://chat.example.com/slack/api/");

    await address.fill("");
    await expect(agentDetailPage.saveConnectionButton()).toBeDisabled();
    await address.fill("https://chat.example.org/slack/api/");
    const update = agentDetailPage.waitForConnectionMutation("PATCH");
    await agentDetailPage.saveConnectionButton().click();
    expect((await update).postDataJSON()).toMatchObject({
      settings: { api_url: "https://chat.example.org/slack/api/" },
    });
  });

  test("puts credentials above the Connection name in the add form", async ({ page }) => {
    await openMessaging();
    await agentDetailPage.addConnectionButton().click();
    await agentDetailPage.selectPlatformButton("Slack").click();

    const topOf = async (locator: Locator) => (await locator.boundingBox())?.y ?? Number.NaN;
    const credentials = await topOf(page.getByText("Credentials", { exact: true }));
    const connectionName = await topOf(page.getByPlaceholder("Slack connection"));
    const connectionSettings = await topOf(page.getByText("Connection settings", { exact: true }));

    expect(credentials).toBeLessThan(connectionName);
    expect(connectionName).toBeLessThan(connectionSettings);
  });

  test("creates another same-platform Connection from the plugin schema", async ({ page }) => {
    await serveSavedSlackConnection(page);
    await agentDetailPage.addConnectionButton().click();
    await agentDetailPage.selectPlatformButton("Discord").click();
    await agentDetailPage.connectionSettingsInput("Allowed channels").fill("channel-two, channel-three");
    const botToken = agentDetailPage.credentialInput("Bot token");
    await botToken.fill("token-two");
    await expect(botToken).toHaveAttribute("type", "password");
    await agentDetailPage.credentialVisibilityButton("Bot token", false).click();
    await expect(botToken).toHaveAttribute("type", "text");
    await agentDetailPage.credentialVisibilityButton("Bot token", true).click();
    await expect(botToken).toHaveAttribute("type", "password");
    const create = agentDetailPage.waitForConnectionMutation("POST");
    await agentDetailPage.connectPlatformButton("Discord").click();
    expect((await create).postDataJSON()).toEqual({
      platform_key: "discord",
      display_name: "Discord",
      enabled: true,
      settings: { allowed_channel_ids: ["channel-two", "channel-three"] },
      credentials: { bot_token: "token-two" },
    });
  });

  test("browses Discord channels for listen-in channels", async ({ page }) => {
    await serveSavedSlackConnection(page);
    await agentDetailPage.addConnectionButton().click();
    await agentDetailPage.selectPlatformButton("Discord").click();
    await agentDetailPage.credentialInput("Bot token").fill("token-one");
    await page.getByRole("button", { name: "Refresh server list" }).click();
    await page.getByText("Choose a server to browse channels, users, and roles").click();
    await page.getByRole("option", { name: "Community" }).click();

    const channelsPreview = page.waitForRequest(
      (request) => request.method() === "POST" && request.url().includes("/connection-directory-preview"),
    );
    await agentDetailPage.browseDirectoryButton("Listen-in channels").click();
    expect((await channelsPreview).postDataJSON()).toMatchObject({
      platform_key: "discord",
      kind: "channels",
      guild_id: "guild-one",
    });
    await agentDetailPage.directoryPickerOption(/#ops/).click();
    await agentDetailPage.directoryPickerConfirmButton().click();
    await expect(page.getByRole("button", { name: "Remove #ops", exact: true })).toBeVisible();
  });

  test("browses Discord servers and channels from the add form using the typed-in bot token", async ({ page }) => {
    await serveSavedSlackConnection(page);
    await agentDetailPage.addConnectionButton().click();
    await agentDetailPage.selectPlatformButton("Discord").click();

    // Browsing needs a bot token, so it stays disabled until one is typed.
    const refresh = page.getByRole("button", { name: "Refresh server list" });
    await expect(refresh).toBeDisabled();
    await agentDetailPage.credentialInput("Bot token").fill("token-one");
    await expect(refresh).toBeEnabled();

    const guildsPreview = page.waitForRequest(
      (request) => request.method() === "POST" && request.url().includes("/connection-directory-preview"),
    );
    await refresh.click();
    expect((await guildsPreview).postDataJSON()).toMatchObject({ platform_key: "discord", kind: "guilds" });

    const refreshedGuildsPreview = page.waitForRequest(
      (request) => request.method() === "POST" && request.url().includes("/connection-directory-preview"),
    );
    await refresh.click();
    expect((await refreshedGuildsPreview).postDataJSON()).toMatchObject({ platform_key: "discord", kind: "guilds" });

    await page.getByText("Choose a server to browse channels, users, and roles").click();
    await page.getByRole("option", { name: "Community" }).click();

    const channelsPreview = page.waitForRequest(
      (request) => request.method() === "POST" && request.url().includes("/connection-directory-preview"),
    );
    await agentDetailPage.browseDirectoryButton("Allowed channels").click();
    expect((await channelsPreview).postDataJSON()).toMatchObject({
      platform_key: "discord",
      kind: "channels",
      guild_id: "guild-one",
    });
    await agentDetailPage.directoryPickerOption(/#ops/).click();
    await agentDetailPage.directoryPickerConfirmButton().click();
    await expect(page.getByRole("button", { name: "Remove #ops", exact: true })).toBeVisible();
  });
});

test.describe("Agent Detail Page — Channels tab, Email connection", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  const EMAIL_ADDRESS = "agent+tommy-4f2a@agents.agentbarn.test";

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }, testInfo) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED" },
    });
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
    await page.route("**/api/v1/organizations/*/communication-platforms", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([
          {
            key: "email",
            display_name: "Email",
            setup_hint: "Agent Barn allocates this agent its own address when the connection is created.",
            schema_version: 1,
            capabilities: ["managed_address", "threads", "webhook_ingress"],
            settings_schema: {
              type: "object",
              properties: {
                sender_policy: { title: "Who may email this agent", type: "string" },
                allowed_senders: { title: "Allowed senders", type: "array", items: { type: "string" } },
              },
            },
            credentials_schema: { type: "object", properties: {} },
          },
        ]),
      });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      const connections =
        testInfo.title === "asks for no credentials on a platform that has none"
          ? []
          : [
              {
                id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
                agent_id: MOCK_AGENT_ID,
                platform_key: "email",
                display_name: "Email",
                enabled: true,
                schema_version: 1,
                settings: { sender_policy: "allowlist", allowed_senders: ["@acme.test"] },
                external_identity: null,
                observed_status: "CONNECTED",
                last_health_at: "2026-01-01T00:00:00Z",
                last_error_code: null,
                last_error_message: null,
                webhook_url: null,
                managed_address: EMAIL_ADDRESS,
                revision: 1,
                created_at: "2026-01-01T00:00:00Z",
                updated_at: "2026-01-01T00:00:00Z",
              },
            ];
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(connections),
      });
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.configureButton().click();
    await agentDetailPage.openConfigurationSection("Messaging");
  });

  test("shows the address people should write to", async ({ page }) => {
    await expect(page.getByTestId("managed-address")).toHaveText(EMAIL_ADDRESS);
  });

  test("offers no webhook URL to paste, because email is reached at its address", async ({ page }) => {
    await expect(page.getByText("Paste this URL into")).toHaveCount(0);
  });

  test("asks for no credentials on a platform that has none", async ({ page }) => {
    await page.getByRole("button", { name: "Add connection" }).click();
    await page.getByRole("button", { name: "Select Email" }).click();

    await expect(page.getByText("Encrypted at rest and never shown again")).toHaveCount(0);
    await expect(page.getByLabel("Connection name")).toBeVisible();
  });
});

test.describe("Agent Detail Page — Skills tab", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED" },
    });
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.skills.interceptGetSkillsRequest();
    await dataSupportPage.skills.interceptGetAgentSkillsRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
    await dataSupportPage.agents.interceptStartAgentRequest();
  });

  async function openSkills() {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.configureButton().click();
    await agentDetailPage.openConfigurationSection("Skills");
  }

  test("Skills tab is clickable and shows the tab panel", async () => {
    await openSkills();
    await expect(agentDetailPage.skillsSearchInput()).toBeVisible();
  });

  test("shows assigned skills when agent has skills", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [mockAssignedSkill] },
    });
    await openSkills();

    const assignedSkillLink = page.locator(
      `a[href="/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/skills/${mockAssignedSkill.id}"]`,
    );
    await expect(assignedSkillLink.getByText("In use", { exact: true })).toBeVisible();
    await expect(agentDetailPage.removeSkillButton()).toBeVisible();
  });

  test("opens an assigned skill detail page from its card", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [mockAssignedSkill] },
    });
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skillId: mockAssignedSkill.id,
      scope: "agent",
      agentId: MOCK_AGENT_ID,
      skill: {
        ...mockCustomSkill,
        id: mockAssignedSkill.id,
        name: mockAssignedSkill.name,
        organizationId: MOCK_ORG_ID,
        isAssignedToAgent: true,
      },
      files: [{ path: "SKILL.md", content: "# GitHub" }],
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest({
      skillId: mockAssignedSkill.id,
      scope: "agent",
      agentId: MOCK_AGENT_ID,
    });

    await openSkills();

    const assignedSkillLink = page.locator(
      `a[href="/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/skills/${mockAssignedSkill.id}"]`,
    );
    await expect(assignedSkillLink).toBeVisible();
    await assignedSkillLink.click();

    await expect(page).toHaveURL(new RegExp(`/agents/${MOCK_AGENT_ID}/skills/${mockAssignedSkill.id}$`));
    await expect(page.getByRole("heading", { name: mockAssignedSkill.name })).toBeVisible();

    const backLink = page.getByRole("link", { name: "Agent skills" });
    await expect(backLink).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/configuration?section=skills`,
    );
  });

  test("shows available skills with source badges", async ({ page }) => {
    await openSkills();
    await expect(agentDetailPage.skillsSearchInput()).toBeVisible();
    const platformSkillCard = page.getByRole("link", { name: /github/ }).first();
    await expect(platformSkillCard).toBeVisible();
    await expect(platformSkillCard.getByText("Built in")).toBeVisible();
    await expect(page.getByRole("link", { name: /my-tool/ }).first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Add", exact: true })).toHaveCount(4);
    await expect(page.getByRole("link", { name: `View details for ${mockPlatformSkill.name}` })).toHaveCount(0);
    await expect(agentDetailPage.skillsSearchInput()).toBeVisible();
  });

  test("opens an available skill detail page and returns to Agent skills", async ({ page }) => {
    await openSkills();
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/skills/${MOCK_PLATFORM_SKILL_ID}/files`,
      async (route) => {
        if (route.request().method() !== "GET") {
          await route.fallback();
          return;
        }
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            ...mockPlatformSkill,
            files: [{ path: "github_skill.md", content: "# GitHub" }],
          }),
        });
      },
    );
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/skills/${MOCK_PLATFORM_SKILL_ID}/versions`,
      async (route) => {
        if (route.request().method() !== "GET") {
          await route.fallback();
          return;
        }
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify([
            {
              version: 1,
              created_by: null,
              created_at: "2026-01-01T00:00:00Z",
              is_pinned_by_agent: false,
            },
          ]),
        });
      },
    );

    await page.getByRole("link", { name: /github/ }).click();

    await expect(page).toHaveURL(new RegExp(`/agents/${MOCK_AGENT_ID}/skills/${MOCK_PLATFORM_SKILL_ID}$`));
    await expect(page.getByRole("heading", { name: mockPlatformSkill.name })).toBeVisible();

    const backLink = page.getByRole("link", { name: "Agent skills" });
    await expect(backLink).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/configuration?section=skills`,
    );
    await backLink.click();
    await expect(page).toHaveURL(new RegExp(`/agents/${MOCK_AGENT_ID}/configuration\\?section=skills$`));
    await expect(agentDetailPage.skillsSearchInput()).toBeVisible();
  });

  test("search filters available skills", async ({ page }) => {
    await openSkills();
    await agentDetailPage.skillsSearchInput().fill(mockCustomSkill.name);
    await expect(page.getByRole("link", { name: /my-tool/ })).toBeVisible();
    await expect(page.getByRole("link", { name: /github/ })).not.toBeVisible();
  });

  test("adding a skill marks its card In use while pending", async ({ page }) => {
    await openSkills();
    await agentDetailPage.addSkillButton().first().click();

    const pendingCard = page.locator("article").filter({ hasText: "· Adding" });
    await expect(pendingCard.getByText("In use", { exact: true })).toBeVisible();
    await expect(page.getByText("· Adding")).toBeVisible();
    await expect(agentDetailPage.cancelSkillButton()).toBeVisible();
    await expect(agentDetailPage.saveSkillsButton()).toBeVisible();
  });

  test("cancelling a pending add removes it from the list", async ({ page }) => {
    await openSkills();
    await agentDetailPage.addSkillButton().first().click();
    await expect(page.getByText("· Adding")).toBeVisible();

    await agentDetailPage.cancelSkillButton().click();

    await expect(page.getByText("· Adding")).not.toBeVisible();
    await expect(agentDetailPage.saveSkillsButton()).toBeDisabled();
  });

  test("removing an assigned skill shows it struck-through with Undo", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [mockAssignedSkill] },
    });
    await openSkills();

    await agentDetailPage.removeSkillButton().click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(page.getByRole("dialog").getByRole("heading", { name: "Remove github?" })).toBeVisible();
    await agentDetailPage.confirmRemoveSkillButton().click();

    await expect(agentDetailPage.undoSkillButton()).toBeVisible();
    await expect(agentDetailPage.saveSkillsButton()).toBeVisible();
  });

  test("undoing a removal restores the skill row", async () => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [mockAssignedSkill] },
    });
    await openSkills();

    await agentDetailPage.removeSkillButton().click();
    await agentDetailPage.confirmRemoveSkillButton().click();
    await agentDetailPage.undoSkillButton().click();

    await expect(agentDetailPage.removeSkillButton()).toBeVisible();
    await expect(agentDetailPage.saveSkillsButton()).toBeDisabled();
  });

  test("adding a skill with required providers shows credentials section", async ({ page }) => {
    await openSkills();
    // github skill requires "github" provider — click Add for it
    await agentDetailPage.addSkillButton().first().click();

    await expect(page.getByText("Required credentials")).toBeVisible();
    await expect(
      page.getByText("Required credentials").locator("..").getByText("GitHub", { exact: true }),
    ).toBeVisible();
  });

  test("save button is disabled when required credentials are incomplete", async () => {
    await openSkills();
    await agentDetailPage.addSkillButton().first().click();

    await expect(agentDetailPage.saveSkillsButton()).toBeDisabled();
  });

  test("saving skills calls the update API", async ({ page }) => {
    await dataSupportPage.agents.interceptUpdateAgentRequest();
    await dataSupportPage.skills.interceptGetSkillsRequest({ body: [mockCustomSkill] });
    await dataSupportPage.skills.interceptGetAgentSkillsRequest({ body: [mockCustomSkill] });

    await openSkills();

    await agentDetailPage.addSkillButton().last().click(); // custom skill — no required providers

    const updatePromise = page.waitForRequest(
      (req) => req.url().includes(`/agents/${MOCK_AGENT_ID}`) && req.method() === "PATCH",
    );
    await agentDetailPage.saveSkillsButton().click();
    await agentDetailPage.applyAndRestartConfirmationButton().click();
    await updatePromise;
  });

  test("required skill shows 'Required' badge and disabled Remove button", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [{ ...mockAssignedSkill, required: true }] },
    });
    await openSkills();

    await expect(page.getByText("Required", { exact: true })).toBeVisible();
    await expect(agentDetailPage.removeSkillButton()).toBeDisabled();
  });

  test("hovering disabled Remove button for required skill shows tooltip", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [{ ...mockAssignedSkill, required: true }] },
    });
    await openSkills();

    await agentDetailPage.removeSkillButton().hover();

    await expect(page.getByText("Required by template")).toBeVisible();
  });
});

test.describe("Agent Detail Page — Keys tab", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED" },
    });
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
    await dataSupportPage.agents.interceptStartAgentRequest();
  });

  async function editIntegrations() {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.configureButton().click();
    await agentDetailPage.openConfigurationSection("Integrations");
    await agentDetailPage.editButton().click();
  }

  test("shows Integrations section", async ({ page }) => {
    await editIntegrations();
    await expect(page.getByText("Add an integration", { exact: true })).toBeVisible();
  });

  test("Save integrations is disabled when nothing is staged", async () => {
    await editIntegrations();
    await expect(agentDetailPage.saveIntegrationsButton()).toBeDisabled();
  });

  test("shows configured secret when agent has one", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", secrets: [mockSecret] },
    });
    await dataSupportPage.agents.interceptValidateIntegrationRequest();
    await editIntegrations();

    await page.locator("summary").filter({ hasText: "GitHub" }).click();
    await expect(page.getByText("Credential configured · value hidden", { exact: true })).toBeVisible();
    await expect(agentDetailPage.removeCredentialButton()).toBeVisible();
  });

  test("removing a credential stages its deletion until Apply", async () => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", secrets: [mockSecret] },
    });
    await editIntegrations();

    await agentDetailPage.removeCredentialButton().click();

    await expect(agentDetailPage.removeCredentialButton()).toHaveCount(0);
    await expect(agentDetailPage.saveIntegrationsButton()).toBeEnabled();
  });

  test("Cancel discards a staged credential removal", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", secrets: [mockSecret] },
    });
    await dataSupportPage.agents.interceptValidateIntegrationRequest();
    await editIntegrations();

    await agentDetailPage.removeCredentialButton().click();
    await page.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(page.getByText("github-secret", { exact: true })).toBeVisible();
    await expect(page.getByRole("switch")).toHaveCount(0);
    await agentDetailPage.editButton().click();

    await page.locator("summary").filter({ hasText: "GitHub" }).click();
    await expect(page.getByText("Credential configured · value hidden", { exact: true })).toBeVisible();
    await expect(agentDetailPage.removeCredentialButton()).toBeVisible();
    await expect(agentDetailPage.saveIntegrationsButton()).toBeDisabled();
  });

  test("failed removal keeps the draft and error available for retry", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", secrets: [mockSecret] },
    });
    await dataSupportPage.agents.interceptValidateIntegrationRequest();
    await dataSupportPage.agents.interceptUpdateAgentRequest({
      status: 409,
      detail: "Secret is used by a skill",
    });
    await dataSupportPage.agents.interceptStartAgentRequest({
      body: { ...mockAgent, status: "RUNNING", secrets: [mockSecret] },
    });
    await editIntegrations();

    await agentDetailPage.removeCredentialButton().click();
    await agentDetailPage.saveIntegrationsButton().click();
    await agentDetailPage.applyAndRestartConfirmationButton().click();

    await expect(
      page.locator('section[aria-label="Integrations"]').getByText("Secret is used by a skill"),
    ).toBeVisible();
    await expect(agentDetailPage.removeCredentialButton()).toHaveCount(0);
    await expect(agentDetailPage.saveIntegrationsButton()).toBeEnabled();
  });
});

test.describe("Agent Detail Page — Personality tab (approval mode)", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", agent_type: "hermes" },
    });
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetTemplateVersionsRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptUpdateAgentRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
    await dataSupportPage.agents.interceptStartAgentRequest();

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.configureButton().click();
    await agentDetailPage.openConfigurationSection("Profile");
    await agentDetailPage.editButton().click();
  });

  test("shows command approval select defaulting to auto from agent data", async ({ page }) => {
    await expect(page.getByRole("combobox", { name: "Command approval" })).toContainText(/Auto/);
  });

  test("saving name & model sends approval_mode in the PATCH request", async ({ page }) => {
    await page.getByRole("combobox", { name: "Command approval" }).click();
    await page.getByRole("option", { name: /Off/ }).click();

    const patchPromise = page.waitForRequest(
      (req) => req.url().includes(`/agents/${MOCK_AGENT_ID}`) && req.method() === "PATCH",
    );
    await page.getByRole("button", { name: /^Apply$/i }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();
    const body = (await patchPromise).postDataJSON() as Record<string, unknown>;

    expect(body.approval_mode).toBe("off");
  });

  test("saving a turn limit sends max_turns in the PATCH request", async ({ page }) => {
    await page.getByRole("spinbutton", { name: "Turn limit" }).fill("150");

    const patchPromise = page.waitForRequest(
      (req) => req.url().includes(`/agents/${MOCK_AGENT_ID}`) && req.method() === "PATCH",
    );
    await page.getByRole("button", { name: /^Apply$/i }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();
    const body = (await patchPromise).postDataJSON() as Record<string, unknown>;

    expect(body.max_turns).toBe(150);
  });

  test("a turn limit outside its bounds cannot be applied", async ({ page }) => {
    await page.getByRole("spinbutton", { name: "Turn limit" }).fill("0");

    await expect(page.getByRole("button", { name: /^Apply$/i })).toBeDisabled();
  });
});

test.describe("Agent Detail Page — Personality tab (approval mode, OpenClaw)", () => {
  test.describe.configure({ mode: "serial" });
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", agent_type: "openclaw" },
    });
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetTemplateVersionsRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptUpdateAgentRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
    await dataSupportPage.agents.interceptStartAgentRequest();

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.configureButton().click();
    await agentDetailPage.openConfigurationSection("Profile");
  });

  test("saving a command approval mode sends it without the Hermes-only settings", async ({ page }) => {
    await agentDetailPage.editButton().click();
    await expect(page.getByText("For now OpenClaw can't ask in Workflows")).toHaveCount(0);
    await page.getByRole("combobox", { name: "Command approval" }).click();
    await page.getByRole("option", { name: /Manual/ }).click();
    await expect(page.getByText("For now OpenClaw can't ask in Workflows")).toBeVisible();

    const patchPromise = page.waitForRequest(
      (req) => req.url().includes(`/agents/${MOCK_AGENT_ID}`) && req.method() === "PATCH",
    );
    await page.getByRole("button", { name: /^Apply$/i }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();
    const body = (await patchPromise).postDataJSON() as Record<string, unknown>;

    expect(body.approval_mode).toBe("manual");
    expect(body).not.toHaveProperty("verbose_mode");
    expect(body).not.toHaveProperty("max_turns");
  });
});

test.describe("Agent Detail Page — Costs tab", () => {
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest();
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetAgentHealthRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
    await dataSupportPage.organizations.interceptGetOrganizationLlmBudget({
      organizationId: TEST_ORG_ID,
    });
  });

  test("renders the agent's totals, averages and failures", async ({ page }) => {
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID);

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    await expect(page.getByTestId("agent-cost-total-spend")).toContainText("$12.50");
    await expect(page.getByTestId("agent-cost-total-spend")).toContainText("8 calls");
    await expect(page.getByTestId("agent-cost-burn-rate")).toContainText("$0.42/day");
    await expect(page.getByTestId("agent-cost-per-call")).toContainText("$1.56");
    await expect(page.getByTestId("agent-cost-tokens")).toContainText("2.0k in · 1.0k out");
    await expect(page.getByTestId("agent-cost-failed-calls")).toContainText("2");
    await expect(page.getByTestId("agent-cost-failed-calls")).toContainText("25% of calls");
    await expect(page.getByTestId("agent-cost-latency")).toContainText("1.8s");
    await expect(page).toHaveURL(/tab=costs/);
  });

  test("carries the month in progress and its projection onto the cards", async ({ page }) => {
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID);

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    const thisMonth = page.getByTestId("agent-cost-this-month");
    await expect(thisMonth).toContainText("$9.00");
    await expect(thisMonth).toContainText("on pace for $30.00");
  });

  test("draws spend, calls, prompt size and the per-call distribution", async ({ page }) => {
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID);

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    for (const name of ["Spend over time", "Calls over time", "Average prompt tokens", "Cost per call"]) {
      await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
    }
  });

  test("breaks the spend down by model, biggest first", async ({ page }) => {
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID);

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    const table = page.getByTestId("agent-cost-by-model");
    await expect(table).toBeVisible();

    // The routing prefix is stripped for display; the server already ranks by spend.
    const models = await table.locator("tbody tr td:first-child").allInnerTexts();
    expect(models).toEqual(["glm-5.2", "gpt-5-mini"]);
    const top = table.locator("tbody tr").first();
    await expect(top).toContainText("$9.00");
    await expect(top).toContainText("72%");
    // $9.00 over 6 calls.
    await expect(top).toContainText("$1.50");
  });

  test("hides the model breakdown when there is nothing to break down", async ({ page }) => {
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID, {
      summary: agentCost({ models_breakdown: [] }),
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    await expect(page.getByRole("heading", { name: "Spend over time" })).toBeVisible();
    await expect(page.getByTestId("agent-cost-by-model")).toBeHidden();
  });

  test("lists the agent's calls without repeating the agent on every row", async ({ page }) => {
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID, {
      calls: { items: [costRecord({ agent_name: "Maya" })], total: 1 },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    const calls = page.getByTestId("agent-calls");
    await expect(calls.getByTestId("cost-row")).toHaveCount(1);
    await expect(calls.getByText("Agent", { exact: true })).toHaveCount(0);
    await expect(page.getByTestId("agent-calls-range")).toHaveText("Showing 1–1 of 1 call");
    // A single page needs no pager.
    await expect(calls.getByRole("button", { name: "Next" })).toHaveCount(0);
  });

  test("pages through calls instead of loading more as the page scrolls", async ({ page }) => {
    const callPages = [10, 10, 3].map((count, pageIndex) =>
      Array.from({ length: count }, (_, i) => costRecord({ request_id: `gen-page${pageIndex + 1}-${i}` })),
    );
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID, {
      calls: { pages: callPages, total: 23 },
    });
    const requestedPages: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes(`/costs/agents/${MOCK_AGENT_ID}/calls`)) {
        requestedPages.push(new URL(request.url()).searchParams.get("page") ?? "");
      }
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    const calls = page.getByTestId("agent-calls");
    await expect(calls.getByTestId("cost-row")).toHaveCount(10);
    await expect(page.getByTestId("agent-calls-range")).toHaveText("Showing 1–10 of 23 calls");

    // Reaching the bottom of the page must not fetch another page.
    await calls.hover();
    await page.mouse.wheel(0, 10_000);
    await calls.getByRole("button", { name: "Next" }).scrollIntoViewIfNeeded();
    await expect(calls.getByTestId("cost-row")).toHaveCount(10);
    expect(requestedPages.every((requested) => requested === "1")).toBe(true);

    await calls.getByRole("button", { name: "Next" }).click();
    await expect(page.getByTestId("agent-calls-range")).toHaveText("Showing 11–20 of 23 calls");
    await expect(calls.getByTestId("cost-row")).toHaveCount(10);

    await calls.getByRole("button", { name: "Next" }).click();
    await expect(page.getByTestId("agent-calls-range")).toHaveText("Showing 21–23 of 23 calls");
    await expect(calls.getByTestId("cost-row")).toHaveCount(3);
    await expect(calls.getByRole("button", { name: "Next" })).toBeDisabled();
  });

  test("sorts the calls from the table and starts again at page one", async ({ page }) => {
    const callPages = [10, 10].map((count, pageIndex) =>
      Array.from({ length: count }, (_, i) => costRecord({ request_id: `gen-page${pageIndex + 1}-${i}` })),
    );
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID, {
      calls: { pages: callPages, total: 20 },
    });
    const callRequests: URLSearchParams[] = [];
    page.on("request", (request) => {
      if (request.url().includes(`/costs/agents/${MOCK_AGENT_ID}/calls`)) {
        callRequests.push(new URL(request.url()).searchParams);
      }
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    const calls = page.getByTestId("agent-calls");
    // Sort orders only this table, so it lives here rather than in the filter bar.
    await expect(page.getByTestId("cost-sort-filter")).toHaveCount(1);
    await calls.getByRole("button", { name: "Next" }).click();
    await expect(page.getByTestId("agent-calls-range")).toHaveText("Showing 11–20 of 20 calls");

    await calls.getByTestId("cost-sort-filter").click();
    await page.getByRole("option", { name: "Most expensive" }).click();

    await expect(page.getByTestId("agent-calls-range")).toHaveText("Showing 1–10 of 20 calls");
    await expect.poll(() => callRequests.at(-1)?.get("sort")).toBe("most_expensive");
    expect(callRequests.at(-1)?.get("page")).toBe("1");
  });

  test("does not leave the previous filter's calls on screen while the new ones load", async ({ page }) => {
    // Held rows are right across a page change and wrong across a filter change:
    // they would show the old selection's calls, and its total, under the new one.
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID, {
      calls: {
        items: Array.from({ length: 9 }, (_, i) => costRecord({ request_id: `gen-unfiltered-${i}` })),
        total: 9,
      },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();
    await expect(page.getByTestId("agent-calls-range")).toHaveText("Showing 1–9 of 9 calls");

    // The filtered response is held until the assertions below have run, so the
    // gap where stale rows used to show is the window under test.
    let release = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route(`**/costs/agents/${MOCK_AGENT_ID}/calls*`, async (route) => {
      const url = new URL(route.request().url());
      if (!url.searchParams.get("model")) return route.fallback();
      await held;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          page: 1,
          page_size: 10,
          total: 2,
          items: [costRecord({ request_id: "gen-filtered-1" }), costRecord({ request_id: "gen-filtered-2" })],
        }),
      });
    });

    await page.getByTestId("cost-model-filter").click();
    await page.getByRole("option", { name: "glm-5.2" }).click();

    // While the filtered page is in flight the table falls back to its skeleton
    // rather than the unfiltered rows and their total.
    await expect(page.getByTestId("agent-calls").getByTestId("cost-row")).toHaveCount(0);
    await expect(page.getByTestId("agent-calls-range")).not.toContainText("of 9 calls");

    release();
    await expect(page.getByTestId("agent-calls-range")).toHaveText("Showing 1–2 of 2 calls");
  });

  test("shows whole months, newest first, comparing the month in progress on its projection", async ({ page }) => {
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID);

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    const rows = page.getByTestId("monthly-costs-table").locator("tbody tr");
    await expect(rows).toHaveCount(3);
    await expect(rows.nth(0)).toContainText("Sep 2026");
    await expect(rows.nth(0)).toContainText("so far");
    await expect(rows.nth(0)).toContainText("~$30.00 projected");
    // $30 projected against August's $20.
    await expect(rows.nth(0)).toContainText("↑ 50%");
    await expect(rows.nth(1)).toContainText("Aug 2026");
    await expect(rows.nth(1)).toContainText("↑ 100%");
    await expect(page.getByTestId("monthly-previous")).toContainText("$20.00");
    await expect(page.getByTestId("monthly-average")).toContainText("$15.00");
  });

  test("reads its window and filters from the URL", async ({ page }) => {
    // The page must not be sourced from the organization summary: that endpoint
    // needs an Organization-wide permission an Agent Access Role never grants.
    const requested = await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID);
    const monthlyRequests: URLSearchParams[] = [];
    page.on("request", (request) => {
      if (request.url().includes(`/costs/agents/${MOCK_AGENT_ID}/monthly`)) {
        monthlyRequests.push(new URL(request.url()).searchParams);
      }
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();
    await expect(page.getByRole("heading", { name: "Spend over time" })).toBeVisible();

    // No range picked: the server chooses the window. Sort orders only the call
    // list, so the summary does not send it.
    expect(requested[0].get("from_date")).toBeNull();
    expect(requested[0].get("to_date")).toBeNull();
    expect(requested[0].get("sort")).toBeNull();

    await page.goto(
      `/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=costs&from=2026-08-01T00:00:00.000Z&to=2026-08-31T00:00:00.000Z&model=litellm/openrouter/z-ai/glm-5.2`,
    );
    await expect(page.getByRole("heading", { name: "Spend over time" })).toBeVisible();

    await expect.poll(() => requested.at(-1)?.get("from_date")).toBe("2026-08-01T00:00:00.000Z");
    expect(requested.at(-1)?.get("to_date")).toBe("2026-08-31T00:00:00.000Z");
    expect(requested.at(-1)?.get("model")).toBe("litellm/openrouter/z-ai/glm-5.2");

    // The monthly table takes the model but never the date range.
    await expect.poll(() => monthlyRequests.at(-1)?.get("model")).toBe("litellm/openrouter/z-ai/glm-5.2");
    expect(monthlyRequests.at(-1)?.get("from_date")).toBeNull();
    expect(monthlyRequests.at(-1)?.get("months")).toBe("12");
  });

  test("labels the picker with the window the server actually used", async ({ page }) => {
    // With no range picked the server applies its own default window, so a static
    // "All dates" would describe the totals beside it as lifetime when they are not.
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID);

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    const picker = page.getByRole("button", { name: "Date range" });
    await expect(picker).toBeVisible();
    // from_date / to_date in the fixture are 2026-08-01 and 2026-08-31.
    await expect(picker).toContainText("Aug 1, 2026");
    await expect(picker).toContainText("Aug 31, 2026");
    await expect(picker).not.toContainText("All dates");
  });

  test("says so plainly when the reader has no cost access to this agent", async ({ page }) => {
    // A reader without cost access is not looking at a failure, so it must not be
    // reported as one.
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID, { summaryStatus: 403 });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    await expect(page.getByText("You don't have access to this agent's costs.")).toBeVisible();
  });

  test("surfaces an error instead of an empty chart when spend fails to load", async ({ page }) => {
    await dataSupportPage.costs.interceptAgentCosts(MOCK_AGENT_ID, { summaryStatus: 500 });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await agentDetailPage.openCostsTab();

    await expect(page.getByText("We couldn't load this agent's spend.")).toBeVisible();
  });

  test("is not offered to a reader without cost access", async () => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, allowed_actions: ["agent.read", "activity.read"] },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);

    await expect(agentDetailPage.agentName("Maya")).toBeVisible();
    await expect(agentDetailPage.costsTab()).toHaveCount(0);
  });
});

test.describe("Agent Detail Page — About tab", () => {
  let agentDetailPage: AgentDetailPage;
  let dataSupportPage: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    agentDetailPage = new AgentDetailPage(page);
    dataSupportPage = new DataSupport(page);

    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
    await dataSupportPage.agents.interceptGetAgentRequest();
    await dataSupportPage.agents.interceptGetAgentTemplateRequest();
    await dataSupportPage.agents.interceptGetAgentHealthRequest();
    await dataSupportPage.agents.interceptGetConversationChannelsRequest();
    await dataSupportPage.agents.interceptGetTemplatesRequest();
    await dataSupportPage.agents.interceptGetAgentConfigurationRequest();
    await dataSupportPage.agents.interceptGetModelsRequest();
  });

  test("leaves spend to the Costs tab", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    await expect(page.getByTestId("agent-about-overview")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Spend over time" })).toHaveCount(0);
  });

  test("summarises how the agent is set up", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    const overview = page.getByTestId("agent-about-overview");
    // The runtime and model sit in the path bar's chip, so the card leaves them out.
    await expect(agentDetailPage.runtimeChip()).toContainText("OpenClaw");
    await expect(agentDetailPage.runtimeChip()).toContainText("gpt-5-mini");
    await expect(overview).not.toContainText("OpenClaw");
    // The blueprint reads off the active configuration, not the raw template key.
    await expect(overview).toContainText("Maya");
    await expect(overview).toContainText("v1");
    await expect(overview).toContainText("Auto — low-risk commands run without asking");
    await expect(overview).toContainText("Mar 14, 2026");
  });

  test("names a Hermes agent's approval mode and its Hermes-only settings", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: {
        ...mockAgent,
        agent_type: "hermes",
        approval_mode: "manual",
        verbose_mode: true,
        max_turns: 150,
        effective_max_turns: 150,
      },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    const overview = page.getByTestId("agent-about-overview");
    await expect(agentDetailPage.runtimeChip()).toContainText("Hermes");
    await expect(overview).toContainText("Manual — every command waits for approval");
    await expect(overview).toContainText("Shows progress while working");
    await expect(overview).toContainText("150 turns per run");
  });

  test("lists the agent's skills without opening configuration", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: {
        ...mockAgent,
        skills: [
          {
            ...mockAssignedSkill,
            version: 3,
            scope: "organization",
            required: true,
          },
          {
            ...mockAssignedSkill,
            id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            name: "jira",
            scope: "agent",
            required_providers: ["jira"],
            update_available: true,
          },
        ],
      },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    const skills = page.getByTestId("agent-about-skills");
    await expect(skills.getByRole("heading", { name: "Skills (2)" })).toBeVisible();
    await expect(skills).toContainText("Required");
    await expect(skills).toContainText("Update available");
    // Provider requirements are named the way the skills catalogue names them.
    await expect(skills).toContainText("GitHub");
    await expect(skills).toContainText("Jira");
    await expect(skills.getByRole("link", { name: /github/i })).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/skills/${mockAssignedSkill.id}`,
    );
  });

  test("says so plainly when the agent has no skills", async ({ page }) => {
    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    await expect(page.getByTestId("agent-about-skills")).toContainText("No skills assigned yet");
  });

  test("shows where the agent can be reached", async ({ page }) => {
    await dataSupportPage.communicationConnections.interceptChannelsRequests({
      agentId: MOCK_AGENT_ID,
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    const messaging = page.getByTestId("agent-about-messaging");
    await expect(messaging).toContainText(mockCommunicationConnection.display_name);
    await expect(messaging).toContainText(`Connected as ${mockCommunicationConnection.external_identity}`);
    await expect(messaging).toContainText("Connected");
  });

  test("falls back to the agent's own platform list when connections fail", async ({ page }) => {
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Connections unavailable" }),
      });
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    const messaging = page.getByTestId("agent-about-messaging");
    await expect(messaging).toContainText("Slack");
    await expect(messaging).toContainText("Discord");
  });

  test("names the accounts the agent can act through", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: {
        ...mockAgent,
        secrets: [
          mockSecret,
          {
            provider: "jira",
            secret_name: "jira-secret",
            shared_credential_id: "77777777-7777-4777-8777-777777777777",
            shared_credential_name: "Team Jira",
          },
        ],
      },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    const integrations = page.getByTestId("agent-about-integrations");
    await expect(integrations).toContainText("GitHub");
    await expect(integrations).toContainText("Agent-owned");
    await expect(integrations).toContainText("Shared · Team Jira");
  });

  test("reads the pinned blueprint without loading the configuration history", async ({ page }) => {
    // /configuration returns every shared and override version with its full
    // content. About only needs the pinned version's name and description.
    // The API read only. A production build prefetches the Configuration *page*
    // (`/dashboard/.../configuration?_rsc=...`) for every link to it, and that
    // path ends the same way.
    const configurationApi = new RegExp(`/api/v1/organizations/[^/]+/agents/${MOCK_AGENT_ID}/configuration$`);
    const configurationReads: string[] = [];
    page.on("request", (request) => {
      if (configurationApi.test(new URL(request.url()).pathname)) {
        configurationReads.push(request.url());
      }
    });
    await dataSupportPage.agents.interceptGetAgentTemplateRequest({
      body: { ...mockAgentTemplate, description: "Answers the support queue." },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    const overview = page.getByTestId("agent-about-overview");
    // Precondition: the blueprint has resolved from its key to its display
    // name, so whatever the Overview reads has been requested and answered.
    await expect(overview.getByRole("heading", { level: 2 })).toContainText("Maya");
    expect(configurationReads).toEqual([]);
    await expect(overview).toContainText("Answers the support queue.");
  });

  test("offers to view rather than manage when the viewer cannot edit", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, allowed_actions: ["agent.read", "activity.read", "cost.read"] },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    await expect(page.getByTestId("agent-about-skills").getByRole("link", { name: "View skills" })).toBeVisible();
    await expect(
      page.getByTestId("agent-about-messaging").getByRole("link", { name: "View", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByTestId("agent-about-integrations").getByRole("link", { name: "View", exact: true }),
    ).toBeVisible();
  });

  test("gates integrations on secret management, not on general edit access", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: {
        ...mockAgent,
        allowed_actions: mockAgentAllowedActions.filter((action) => action !== "agent.secret.manage"),
      },
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    await expect(page.getByTestId("agent-about-skills").getByRole("link", { name: "Manage skills" })).toBeVisible();
    await expect(
      page.getByTestId("agent-about-messaging").getByRole("link", { name: "Manage", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByTestId("agent-about-integrations").getByRole("link", { name: "View", exact: true }),
    ).toBeVisible();
  });

  test("names platforms the way the server does", async ({ page }) => {
    await dataSupportPage.agents.interceptGetAgentRequest({
      body: { ...mockAgent, configured_platform_keys: ["teams", "web"] },
    });
    await page.route("**/api/v1/organizations/*/communication-platforms", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([
          { ...mockCommunicationPlatforms[0], key: "teams", display_name: "Microsoft Teams" },
          { ...mockCommunicationPlatforms[0], key: "web", display_name: "Web Chat" },
        ]),
      });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Connections unavailable" }),
      });
    });

    await agentDetailPage.goto(MOCK_AGENT_ID);
    await page.getByRole("complementary").getByRole("link", { name: "Overview", exact: true }).click();

    const messaging = page.getByTestId("agent-about-messaging");
    await expect(messaging).toContainText("Microsoft Teams");
    await expect(messaging).toContainText("Web Chat");
  });
});
