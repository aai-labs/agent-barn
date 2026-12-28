import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { MOCK_AGENT_ID, mockAgent, mockAgentAllowedActions } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const SLACK = "11111111-aaaa-4aaa-8aaa-111111111111";
const TELEGRAM = "22222222-bbbb-4bbb-8bbb-222222222222";
const EMAIL = "33333333-cccc-4ccc-8ccc-333333333333";
const SHARE_ID = "5a5a5a5a-5a5a-4a5a-8a5a-5a5a5a5a5a5a";
const TOKEN = "conversationShareToken_0123456789abcdefghij";

const id = (index: number) => `0000000${index}-0000-4000-8000-000000000000`;

const channels = [
  {
    connection_id: SLACK,
    connection_name: "Acme Slack",
    platform_key: "slack",
    channel_id: "C0SUPPORT",
    channel_name: "support",
    conversation_type: "CHANNEL",
  },
  {
    connection_id: TELEGRAM,
    connection_name: "Support bot",
    platform_key: "telegram",
    channel_id: "9001",
    channel_name: "Dana",
    conversation_type: "DM",
  },
  {
    connection_id: EMAIL,
    connection_name: "Support inbox",
    platform_key: "email",
    channel_id: "invoice-thread",
    channel_name: "Invoice question",
    conversation_type: "CHANNEL",
  },
];

function message(index: number, sender: string | null, content: string, threadId: string | null = null) {
  return {
    id: id(index),
    connection_id: SLACK,
    direction: sender ? "INBOUND" : "OUTBOUND",
    thread_id: threadId,
    sender_id: sender ? `U-${sender.toUpperCase()}` : null,
    sender_name: sender,
    content,
    occurred_at: `2026-12-02T09:0${index}:00Z`,
  };
}

const thread = {
  root: message(1, "Alice", "Billing export is failing"),
  replies: [
    message(2, null, "Which account?", "1764666060.000000"),
    message(3, "Bob", "Acme, since Monday", "1764666060.000000"),
    message(4, "Alice", "Same for Globex", "1764666060.000000"),
  ],
};

/** The preview the API gives for the thread: numbered across the thread, names for the sharer. */
const threadPreview = [
  {
    id: id(1),
    from_agent: false,
    sender_label: "User 1",
    participant: "p1",
    sender_name: "Alice",
    content: "Billing export is failing",
  },
  {
    id: id(2),
    from_agent: true,
    sender_label: "Maya",
    participant: null,
    sender_name: null,
    content: "Which account?",
  },
  {
    id: id(3),
    from_agent: false,
    sender_label: "User 2",
    participant: "p2",
    sender_name: "Bob",
    content: "Acme, since Monday",
  },
  {
    id: id(4),
    from_agent: false,
    sender_label: "User 1",
    participant: "p1",
    sender_name: "Alice",
    content: "Same for Globex",
  },
].map((item, index) => ({
  ...item,
  occurred_at: `2026-12-02T09:0${index + 1}:00Z`,
  thread_key: "t1",
  thread_root: index === 0,
}));

/** The channel's preview: the thread above, then a second one about an invoice. */
const channelPreview = [
  ...threadPreview,
  ...[
    {
      id: id(7),
      from_agent: false,
      sender_label: "User 3",
      participant: "p3",
      sender_name: "Cara",
      content: "Where is my invoice PDF?",
    },
    {
      id: id(8),
      from_agent: true,
      sender_label: "Maya",
      participant: null,
      sender_name: null,
      content: "Under Billing, Documents.",
    },
    {
      id: id(9),
      from_agent: false,
      sender_label: "User 3",
      participant: "p3",
      sender_name: "Cara",
      content: "Found it, thanks",
    },
  ].map((item, index) => ({
    ...item,
    occurred_at: `2026-12-02T11:0${index}:00Z`,
    thread_key: "t7",
    thread_root: index === 0,
  })),
];

const dmPreview = [
  {
    id: id(5),
    from_agent: false,
    sender_label: "User 1",
    participant: "p1",
    sender_name: "Dana",
    content: "Can you reset my password?",
  },
  { id: id(6), from_agent: true, sender_label: "Maya", participant: null, sender_name: null, content: "Done." },
].map((item, index) => ({ ...item, occurred_at: `2026-12-02T10:0${index}:00Z` }));

/** Opens the Agent's Conversations with the given actions; returns the sharing requests. */
async function openConversations(page: Page, allowedActions: string[]) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  await data.agents.interceptGetAgentRequest({ body: { ...mockAgent, allowed_actions: allowedActions } });
  await data.agents.interceptGetAgentTemplateRequest();
  await data.agents.interceptGetAgentHealthRequest();
  await data.agents.interceptGetConversationChannelsRequest({ body: channels });
  await data.agents.interceptGetTemplatesRequest();
  await data.agents.interceptGetAgentConfigurationRequest();
  await data.agents.interceptGetModelsRequest();

  await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/conversations/connections/**`, (route) => {
    const isSlack = route.request().url().includes(SLACK);
    const dm = {
      root: { ...message(5, "Dana", "Can you reset my password?"), connection_id: TELEGRAM },
      replies: [],
    };
    const dmReply = { root: { ...message(6, null, "Done."), connection_id: TELEGRAM }, replies: [] };
    return route.fulfill({
      json: { threads: isSlack ? [thread] : [dm, dmReply], has_more: false, next_cursor: null },
    });
  });

  const sent: { previews: URL[]; create?: Record<string, unknown> } = { previews: [] };
  await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts/conversation-preview**", (route) => {
    const url = new URL(route.request().url());
    sent.previews.push(url);
    const messages =
      url.searchParams.get("connection_id") !== SLACK
        ? dmPreview
        : url.searchParams.has("thread_root_id")
          ? threadPreview
          : channelPreview;
    return route.fulfill({ json: { messages, has_earlier: false, max_messages: 500, own_name: null } });
  });
  await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts", (route) => {
    sent.create = route.request().postDataJSON();
    return route.fulfill({
      status: 201,
      json: {
        shared_transcript: {
          id: SHARE_ID,
          agent_id: MOCK_AGENT_ID,
          title: "Acme, since Monday",
          platform_key: "slack",
          message_count: 3,
          view_count: 0,
          created_at: "2026-12-03T10:00:00Z",
          revoked_at: null,
        },
        token: TOKEN,
        path: `/s/${TOKEN}`,
      },
    });
  });

  await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}?tab=conversations`);
  return sent;
}

const OWNER = [...mockAgentAllowedActions, "agent.conversation.share"];

test.describe("Share from Conversations", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("an Owner shares part of a thread with every person anonymized", async ({ page }) => {
    const sent = await openConversations(page, OWNER);

    // The channel counts the thread's first message with its replies, as the dialog does.
    await expect(page.getByText("Thread · 4 messages")).toBeVisible();
    await page.getByRole("button", { name: "Share thread" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this thread" });
    await expect(dialog.getByText("User 1 · Alice").first()).toBeVisible();
    await expect(dialog.getByText("User 2 · Bob")).toBeVisible();
    await expect(dialog.getByRole("checkbox", { name: /Show my name/ })).toHaveCount(0);
    await dialog.getByRole("tab", { name: /People/ }).click();
    await expect(
      dialog.getByText("Readers see each person as User 1, User 2 and so on, or the label you give them."),
    ).toBeVisible();
    await expect(dialog.getByText("names written inside messages are", { exact: false })).toBeVisible();
    await dialog.getByRole("tab", { name: /Messages/ }).click();

    await expect(dialog.getByText("Thread 01 · 4 messages")).toBeVisible();

    // Leaving Alice's opening message out makes Bob the first participant of this share.
    await dialog.getByRole("checkbox", { name: "Include message 1" }).click();
    await expect(dialog.getByText("Left out", { exact: true })).toBeVisible();
    await expect(dialog.getByText("User 1 · Bob")).toBeVisible();
    await expect(dialog.getByText("User 2 · Alice")).toBeVisible();
    await expect(dialog.getByText("Thread 01 · 3 messages")).toBeVisible();

    await dialog.getByRole("button", { name: "Create link" }).click();
    await expect(page.getByRole("dialog", { name: "Share link ready" })).toBeVisible();

    expect(sent.previews.map((url) => Object.fromEntries(url.searchParams))).toEqual([
      { connection_id: SLACK, channel_id: "C0SUPPORT", thread_root_id: id(1) },
    ]);
    expect(sent.create).toEqual({
      source: { kind: "CONVERSATION", connection_id: SLACK, channel_id: "C0SUPPORT", thread_root_id: id(1) },
      first_message_id: id(2),
      last_message_id: id(4),
      excluded_message_ids: [],
      included_message_ids: [id(2), id(3), id(4)],
      show_own_name: false,
    });
  });

  test("sharing a direct message warns that it was written privately", async ({ page }) => {
    const sent = await openConversations(page, OWNER);

    await page.getByRole("button", { name: /Dana/ }).first().click();
    await page.getByRole("button", { name: "Share direct message" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this direct message" });
    await expect(dialog.getByRole("note").filter({ hasText: "This is a direct message" })).toBeVisible();
    await expect(dialog.getByText("Someone wrote to Maya privately.", { exact: false })).toBeVisible();
    await expect(dialog.getByText("User 1 · Dana")).toBeVisible();
    await expect(dialog.getByText(/^Thread/)).toHaveCount(0);

    expect(Object.fromEntries(sent.previews[0].searchParams)).toEqual({
      connection_id: TELEGRAM,
      channel_id: "9001",
    });
  });

  test("a thread bar says how the share will show the thread as messages are left out", async ({ page }) => {
    await openConversations(page, OWNER);

    await page.getByRole("button", { name: "Share thread" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this thread" });
    await expect(dialog.getByText("Thread 01 · 4 messages")).toBeVisible();

    await dialog.getByRole("checkbox", { name: "Include message 1" }).click();
    await dialog.getByRole("checkbox", { name: "Include message 3" }).click({ modifiers: ["Shift"] });
    await expect(dialog.getByText("Thread · shared as a single message")).toBeVisible();

    await dialog.getByRole("checkbox", { name: "Include message 4" }).click();
    await expect(dialog.getByText("Thread · left out")).toBeVisible();
  });

  test("names the date filters by their labels", async ({ page }) => {
    await openConversations(page, OWNER);

    await expect(page.getByLabel("From", { exact: true })).toHaveAttribute("type", "datetime-local");
    await expect(page.getByLabel("To", { exact: true })).toHaveAttribute("type", "datetime-local");
  });

  test("searching a channel finds one thread to share on its own", async ({ page }) => {
    const sent = await openConversations(page, OWNER);

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await expect(dialog.getByText("7 of 7 messages selected.", { exact: false })).toBeVisible();

    // A match inside a thread shows the whole thread.
    await dialog.getByRole("searchbox", { name: "Search messages" }).fill("INVOICE");
    await expect(dialog.getByText("Billing export is failing")).toHaveCount(0);
    await expect(dialog.getByText("Thread 02 · 3 messages")).toBeVisible();
    await expect(dialog.getByText("Found it, thanks")).toBeVisible();
    await expect(dialog.getByText("3 shown", { exact: false })).toBeVisible();

    await dialog.getByRole("button", { name: "Select only these" }).click();
    await expect(dialog.getByText("3 of 7 messages selected.", { exact: false })).toBeVisible();

    // A sender's name finds their messages too.
    await dialog.getByRole("searchbox", { name: "Search messages" }).fill("bob");
    await expect(dialog.getByText("Billing export is failing")).toBeVisible();
    await expect(dialog.getByText("Found it, thanks")).toHaveCount(0);

    await dialog.getByRole("searchbox", { name: "Search messages" }).fill("nothing like this");
    await expect(dialog.getByText("No messages match “nothing like this”.")).toBeVisible();

    await dialog.getByRole("button", { name: "Create link" }).click();
    await expect(page.getByRole("dialog", { name: "Share link ready" })).toBeVisible();
    expect(sent.create).toEqual({
      source: { kind: "CONVERSATION", connection_id: SLACK, channel_id: "C0SUPPORT" },
      first_message_id: id(7),
      last_message_id: id(9),
      excluded_message_ids: [],
      included_message_ids: [id(7), id(8), id(9)],
      show_own_name: false,
    });
  });

  test("a reply posted after other messages shows under its thread, like the channel", async ({ page }) => {
    const sent = await openConversations(page, OWNER);
    const late = {
      id: "0000000a-0000-4000-8000-000000000000",
      from_agent: true,
      sender_label: "Maya",
      participant: null,
      sender_name: null,
      content: "Fixed for both now",
      occurred_at: "2026-12-02T12:00:00Z",
      thread_key: "t1",
      thread_root: false,
    };
    await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts/conversation-preview**", (route) =>
      route.fulfill({
        json: { messages: [...channelPreview, late], has_earlier: false, max_messages: 500, own_name: null },
      }),
    );

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    const first = dialog.getByRole("group", { name: "Thread 01 · 5 messages" });
    await expect(first.getByText("Billing export is failing")).toBeVisible();
    await expect(first.getByText("Fixed for both now")).toBeVisible();
    await expect(first.getByText("Under Billing, Documents.")).toHaveCount(0);

    // Shift-click runs down the list as shown: the first thread, not the invoice thread posted before the late reply.
    await dialog.getByRole("checkbox", { name: "Include message 1" }).click();
    await dialog.getByRole("checkbox", { name: "Include message 8" }).click({ modifiers: ["Shift"] });
    await expect(dialog.getByText("Thread · left out")).toBeVisible();
    await expect(dialog.getByRole("checkbox", { name: "Include message 5" })).toBeChecked();

    // A thread's checkbox takes the whole thread back; folding it hides its replies, not its first message.
    await dialog.getByRole("checkbox", { name: "Include the whole thread: Thread · left out" }).click();
    await expect(first).toBeVisible();
    await dialog.getByRole("button", { name: "Thread 01 · 5 messages" }).click();
    await expect(dialog.getByText("Fixed for both now")).toHaveCount(0);
    await expect(first.getByText("Billing export is failing")).toBeVisible();
    await dialog.getByRole("checkbox", { name: "Include the whole thread: Thread 01 · 5 messages" }).click();

    await dialog.getByRole("button", { name: "Create link" }).click();
    await expect(page.getByRole("dialog", { name: "Share link ready" })).toBeVisible();
    expect(sent.create).toMatchObject({ included_message_ids: [id(7), id(8), id(9)] });
  });

  test("a thread whose first message isn't loaded yet fits a phone screen", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openConversations(page, OWNER);
    await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts/conversation-preview**", (route) =>
      // The page before never answers, so the thread's first message stays unloaded.
      new URL(route.request().url()).searchParams.has("before_id")
        ? new Promise<void>(() => {})
        : route.fulfill({
            json: {
              // The invoice thread's replies, its first message on the page before.
              messages: channelPreview.slice(5),
              has_earlier: true,
              next_cursor: { before_occurred_at: "2026-12-02T11:01:00Z", before_id: id(8) },
              max_messages: 500,
              own_name: null,
            },
          }),
    );

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await expect(dialog.getByText("started earlier", { exact: false })).toBeVisible();
    const overflow = await dialog.evaluate((element) => element.scrollWidth - element.clientWidth);
    expect(overflow).toBe(0);
  });

  test("long messages wrap inside the dialog instead of widening it", async ({ page }) => {
    await openConversations(page, OWNER);
    const long = [
      '*Not specified.*\n\nThe documents define `CAUTION` as a safety message type — "Indicates a hazardous situation which, if not avoided, could result in injury" — but the ingested text has no image metadata at all.',
      "crawl the bitbucket and give me a strategy to ingest the image metadata into the agent metadata store for every manual we have",
      "See https://bitbucket.example.com/projects/DOCS/repos/manuals/browse/very/long/path/that/never/breaks/anywhere/at/all/caution-icon.svg",
    ];
    await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts/conversation-preview**", (route) =>
      route.fulfill({
        json: {
          messages: channelPreview.map((item, index) => ({ ...item, content: long[index % long.length] })),
          has_earlier: false,
          max_messages: 500,
          own_name: null,
        },
      }),
    );

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await expect(dialog.getByText("7 of 7 messages selected.", { exact: false })).toBeVisible();

    const overflow = await dialog.evaluate((element) => element.scrollWidth - element.clientWidth);
    expect(overflow).toBe(0);
    await expect(dialog.getByRole("button", { name: "Create link" })).toBeInViewport();
  });

  test("a sharer labels people instead of numbering them", async ({ page }) => {
    const sent = await openConversations(page, OWNER);

    await page.getByRole("button", { name: "Share thread" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this thread" });
    const messagesTab = dialog.getByRole("tab", { name: /Messages/ });
    const peopleTab = dialog.getByRole("tab", { name: /People/ });
    await expect(peopleTab).toHaveText(/People\s*2/);
    await peopleTab.click();
    const alice = dialog.getByRole("textbox", { name: "Label for Alice" });
    const bob = dialog.getByRole("textbox", { name: "Label for Bob" });
    await expect(alice).toHaveAttribute("placeholder", "User 1");

    await alice.fill("Customer");

    // Readers must be able to tell people apart, and the Agent keeps its name.
    await bob.fill("customer");
    await expect(dialog.getByRole("alert").filter({ hasText: "Alice already uses this label." })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Create link" })).toBeDisabled();
    await bob.fill("Maya");
    await expect(dialog.getByRole("alert").filter({ hasText: "Maya is the Agent's name." })).toBeVisible();
    await expect(peopleTab.getByRole("img", { name: "needs attention" })).toBeVisible();
    await bob.fill("  Support   lead ");
    await expect(dialog.getByRole("button", { name: "Create link" })).toBeEnabled();
    await expect(peopleTab.getByRole("img", { name: "needs attention" })).toHaveCount(0);

    // The messages show the labels; leaving Alice's opening message out makes Bob the share's first person.
    await messagesTab.click();
    await expect(dialog.getByText("Customer · Alice").first()).toBeVisible();
    await dialog.getByRole("checkbox", { name: "Include message 1" }).click();
    await peopleTab.click();
    await expect(bob).toHaveAttribute("placeholder", "User 1");
    await dialog.getByRole("button", { name: "Create link" }).click();
    await expect(page.getByRole("dialog", { name: "Share link ready" })).toBeVisible();
    expect(sent.create).toMatchObject({
      included_message_ids: [id(2), id(3), id(4)],
      participant_labels: { "1": "Support lead", "2": "Customer" },
    });
  });

  test("an email conversation can't be shared: quoted replies and signatures name people", async ({ page }) => {
    await openConversations(page, OWNER);

    await page
      .getByRole("button", { name: /Invoice question/ })
      .first()
      .click();
    await expect(page.getByText("Can you reset my password?")).toBeVisible();
    await expect(page.getByRole("button", { name: /^Share (thread|channel|direct message)$/ })).toHaveCount(0);
  });

  test("an Agent Editor sees no way to share", async ({ page }) => {
    await openConversations(page, mockAgentAllowedActions);

    await expect(page.getByText("Billing export is failing")).toBeVisible();
    await expect(page.getByRole("button", { name: /^Share (thread|channel|direct message)$/ })).toHaveCount(0);
  });
});

/** What a test makes one preview request do: answer, fail with a status, or drop. */
type Answer = "ok" | number | "drop";

/**
 * A long channel's preview, served a hundred at a time, latest first, like the API.
 * `answer` decides each request by its number (0 for the first) and may wait first.
 */
async function serveLongChannel(
  page: Page,
  total: number,
  answer: (call: number) => Answer | Promise<Answer> = () => "ok",
) {
  const longId = (index: number) => `${String(index).padStart(8, "0")}-0000-4000-8000-000000000000`;
  const at = (index: number) => new Date(Date.UTC(2026, 11, 1) + index * 60_000).toISOString();
  const all = Array.from({ length: total }, (_, index) => ({
    id: longId(index),
    from_agent: index % 2 === 1,
    sender_label: index % 2 === 1 ? "Maya" : "User",
    participant: index % 2 === 1 ? null : "alice",
    sender_name: index % 2 === 1 ? null : "Alice",
    content: `message ${index}`,
    occurred_at: at(index),
    thread_key: null,
  }));
  const cursors: (string | null)[] = [];
  await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts/conversation-preview**", async (route) => {
    const before = new URL(route.request().url()).searchParams.get("before_id");
    cursors.push(before);
    const outcome = await answer(cursors.length - 1);
    if (outcome === "drop") return route.abort("connectionfailed");
    if (outcome !== "ok") return route.fulfill({ status: outcome, json: { detail: "Unavailable" } });
    const end = before === null ? total : all.findIndex((message) => message.id === before);
    const start = Math.max(0, end - 100);
    return route.fulfill({
      json: {
        messages: all.slice(start, end),
        has_earlier: start > 0,
        next_cursor: start > 0 ? { before_occurred_at: at(start), before_id: longId(start) } : null,
        max_messages: 500,
        own_name: null,
      },
    });
  });
  return { cursors, longId };
}

test.describe("Share a long channel from Conversations", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("opens on the latest hundred and loads earlier ones on scrolling up", async ({ page }) => {
    await openConversations(page, OWNER);
    const { cursors, longId } = await serveLongChannel(page, 250);

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await expect(dialog.getByRole("note").filter({ hasText: "Anyone with the link can read it" })).toContainText(
      "Email addresses and common API keys are replaced",
    );
    await expect(dialog.getByText("100 of 100 loaded messages selected.", { exact: false })).toBeVisible();
    await expect(dialog.getByText("message 249", { exact: true })).toBeInViewport();

    await dialog.getByRole("list", { name: "Messages" }).evaluate((list) => list.scrollTo({ top: 0 }));
    await expect(dialog.getByText("100 of 200 loaded messages selected.", { exact: false })).toBeVisible();
    expect(cursors.slice(0, 2)).toEqual([null, longId(150)]);
    // The place the sharer scrolled to stays on screen once the earlier page is above it.
    await expect(dialog.getByText("message 150", { exact: true })).toBeInViewport();
  });

  test("Select all loads the messages not loaded yet, up to the most a share holds", async ({ page }) => {
    const sent = await openConversations(page, OWNER);
    const { cursors, longId } = await serveLongChannel(page, 620);

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await expect(dialog.getByText("100 of 100 loaded messages selected.", { exact: false })).toBeVisible();

    await dialog.getByRole("button", { name: "Select all" }).click();
    await expect(dialog.getByText("500 of 500 loaded messages selected.", { exact: false })).toBeVisible();
    expect(cursors).toHaveLength(5);

    await dialog.getByRole("button", { name: "Create link" }).click();
    await expect(page.getByRole("dialog", { name: "Share link ready" })).toBeVisible();
    const included = sent.create?.included_message_ids as string[];
    expect(included).toHaveLength(500);
    expect(sent.create).toMatchObject({ first_message_id: longId(120), last_message_id: longId(619) });
  });
});

/** A promise and the function that settles it, to hold a request until the test lets it go. */
function gate() {
  let open = () => {};
  const opened = new Promise<void>((resolve) => (open = resolve));
  return { opened, open };
}

test.describe("Share from Conversations on a slow or failing connection", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("a slow first page says so", async ({ page }) => {
    await page.clock.install();
    await openConversations(page, OWNER);
    const held = gate();
    await serveLongChannel(page, 150, async () => {
      await held.opened;
      return "ok" as const;
    });

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await expect(dialog.getByText("Loading the messages…")).toBeVisible();
    await page.clock.fastForward(6000);
    await expect(dialog.getByText("This is taking longer than usual", { exact: false })).toBeVisible();

    held.open();
    await expect(dialog.getByText("100 of 100 loaded messages selected.", { exact: false })).toBeVisible();
  });

  test("a first page that fails can be tried again; a refusal is not offered again", async ({ page }) => {
    await openConversations(page, OWNER);
    let down = true;
    const { cursors } = await serveLongChannel(page, 150, () => (down ? 503 : "ok"));

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await expect(dialog.getByRole("alert")).toContainText("Couldn't load the messages.");
    // One silent retry, then the sharer decides.
    expect(cursors).toHaveLength(2);

    down = false;
    await dialog.getByRole("button", { name: "Try again" }).click();
    await expect(dialog.getByText("100 of 100 loaded messages selected.", { exact: false })).toBeVisible();
  });

  test("a refused first page offers no Try again and is asked once", async ({ page }) => {
    await openConversations(page, OWNER);
    const { cursors } = await serveLongChannel(page, 150, () => 403);

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await expect(dialog.getByRole("alert")).toContainText("You do not have permission");
    await expect(dialog.getByRole("button", { name: "Try again" })).toHaveCount(0);
    expect(cursors).toHaveLength(1);
  });

  test("an earlier page that fails waits for Try again instead of retrying on every scroll", async ({ page }) => {
    await openConversations(page, OWNER);
    let down = true;
    const { cursors } = await serveLongChannel(page, 250, (call) => (call > 0 && down ? "drop" : "ok"));

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    const list = dialog.getByRole("list", { name: "Messages" });
    await expect(dialog.getByText("100 of 100 loaded messages selected.", { exact: false })).toBeVisible();

    await list.evaluate((element) => element.scrollTo({ top: 0 }));
    await expect(list.getByRole("alert")).toContainText("Couldn't load earlier messages.");
    const asked = cursors.length;
    await list.evaluate((element) => element.scrollTo({ top: 40 }));
    await list.evaluate((element) => element.scrollTo({ top: 0 }));
    await page.waitForTimeout(1500);
    expect(cursors).toHaveLength(asked);

    down = false;
    await list.getByRole("button", { name: "Try again" }).click();
    await expect(dialog.getByText("100 of 200 loaded messages selected.", { exact: false })).toBeVisible();
  });

  test("Select all that fails part way leaves the selection as it was, and Try again finishes it", async ({ page }) => {
    const sent = await openConversations(page, OWNER);
    let down = true;
    await serveLongChannel(page, 620, (call) => (call >= 3 && down ? 503 : "ok"));

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await dialog.getByRole("checkbox", { name: "Include message 100" }).click();
    await expect(dialog.getByText("99 of 100 loaded messages selected.", { exact: false })).toBeVisible();

    await dialog.getByRole("button", { name: "Select all" }).click();
    await expect(dialog.getByRole("alert").filter({ hasText: "Select all stopped" })).toBeVisible();
    await expect(dialog.getByText("99 of 300 loaded messages selected.", { exact: false })).toBeVisible();

    down = false;
    await dialog.getByRole("button", { name: "Try again" }).click();
    await expect(dialog.getByText("500 of 500 loaded messages selected.", { exact: false })).toBeVisible();
    await dialog.getByRole("button", { name: "Create link" }).click();
    await expect(page.getByRole("dialog", { name: "Share link ready" })).toBeVisible();
    expect(sent.create?.included_message_ids).toHaveLength(500);
  });

  test("Stop ends Select all and keeps the selection", async ({ page }) => {
    await openConversations(page, OWNER);
    const held = gate();
    const { cursors } = await serveLongChannel(page, 620, async (call) => {
      if (call === 2) await held.opened;
      return call > 2 ? 503 : ("ok" as const);
    });

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await dialog.getByRole("button", { name: "Select all" }).click();
    await expect(dialog.getByText("Loading messages to select: 200 of up to 500…", { exact: false })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Create link" })).toBeDisabled();

    await dialog.getByRole("button", { name: "Stop" }).click();
    await expect(dialog.getByText("100 of 200 loaded messages selected.", { exact: false })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Select all" })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Create link" })).toBeEnabled();
    held.open();

    // A page that fails after Stop is reported, not retried for ever behind the sharer's back.
    await dialog.getByRole("list", { name: "Messages", exact: true }).evaluate((list) => list.scrollTo({ top: 0 }));
    await expect(dialog.getByText("Couldn't load earlier messages.", { exact: false })).toBeVisible();
    const asked = cursors.length;
    await page.waitForTimeout(1500);
    expect(cursors.length).toBe(asked);
  });

  test("a search doesn't load earlier pages by itself, even when few rows are left to fill the list", async ({
    page,
  }) => {
    await openConversations(page, OWNER);
    const { cursors } = await serveLongChannel(page, 620);

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await dialog.getByRole("searchbox", { name: "Search messages" }).fill("message 619");
    await expect(dialog.getByText("1 shown", { exact: false })).toBeVisible();
    await page.waitForTimeout(1500);
    expect(cursors).toHaveLength(1);
    await expect(dialog.getByRole("button", { name: "Load earlier messages" })).toBeVisible();
  });

  test("while a link is created the dialog stays open, and a lost answer says the link may exist", async ({ page }) => {
    await openConversations(page, OWNER);
    await serveLongChannel(page, 20);
    const held = gate();
    await page.route("**/api/v1/organizations/*/agents/*/shared-transcripts", async (route) => {
      await held.opened;
      return route.abort("connectionfailed");
    });

    await page.getByRole("button", { name: "Share channel" }).click();
    const dialog = page.getByRole("dialog", { name: "Share this channel" });
    await dialog.getByRole("button", { name: "Create link" }).click();
    await expect(dialog.getByRole("button", { name: "Creating link…" })).toBeDisabled();
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeDisabled();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeVisible();

    held.open();
    await expect(dialog.getByRole("alert").filter({ hasText: "No answer came back" })).toContainText(
      "the link may have been created",
    );
    await expect(dialog.getByRole("link", { name: "Shared chats" })).toHaveAttribute("href", /tab=shared-chats/);
    // In view without scrolling: nothing, such as the sticky footer, covers it.
    const covered = await dialog
      .getByRole("alert")
      .filter({ hasText: "No answer came back" })
      .evaluate((alert) => {
        const box = alert.getBoundingClientRect();
        const top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return !top || !alert.contains(top);
      });
    expect(covered).toBe(false);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
  });
});
