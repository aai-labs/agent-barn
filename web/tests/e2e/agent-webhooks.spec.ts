import { expect, test } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import {
  MOCK_ROTATED_WEBHOOK_TOKEN,
  MOCK_SIGNING_SECRET,
  MOCK_WEBHOOK_TOKEN,
  mockAgentWebhook,
} from "../fixtures/agent-webhooks";
import { AgentWebhooksPage } from "../pages/agent-webhooks-page.po";
import {
  MOCK_AGENT_ID,
  mockAgent,
  mockAgentAllowedActions,
} from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

test.describe("Agent Webhooks", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    const dataSupport = new DataSupport(page);
    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: mockAgent });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.agentWebhooks.interceptWebhookRequests({
      agentId: MOCK_AGENT_ID,
    });
  });

  test("reveals the signing secret once with a prompt-only example request", async ({
    page,
  }) => {
    const webhooksPage = new AgentWebhooksPage(page);

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await webhooksPage.createWebhook("CI pipeline");

    await expect(webhooksPage.signingSecret()).toHaveValue(MOCK_SIGNING_SECRET);
    await expect(webhooksPage.exampleRequest()).toContainText(
      `BODY='{"prompt":"Say Hi!"}'`,
    );
    await expect(webhooksPage.exampleRequest()).toContainText(
      `printf '%s.%s' "$TIMESTAMP" "$BODY"`,
    );
    await expect(webhooksPage.exampleRequest()).toContainText(
      "X-AgentBarn-Timestamp: $TIMESTAMP",
    );
    await expect(webhooksPage.exampleRequest()).not.toContainText("event_id");
    await expect(
      page.getByText(/Only prompt is required, up to 5,000 characters/),
    ).toBeVisible();

    await webhooksPage.acknowledgeSecretButton().click();
    await expect(
      page.getByRole("heading", { name: "CI pipeline" }),
    ).toBeVisible();
    await expect(page.getByText(MOCK_SIGNING_SECRET)).toHaveCount(0);
  });

  test("reveals a bearer token once with a header example that needs no signing", async ({
    page,
  }) => {
    const webhooksPage = new AgentWebhooksPage(page);

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await webhooksPage.createWebhook("Jira PROJ", { authMode: "token" });

    await expect(webhooksPage.token()).toHaveValue(MOCK_WEBHOOK_TOKEN);
    await expect(webhooksPage.signingSecret()).toHaveCount(0);
    await expect(webhooksPage.exampleRequest()).toContainText(
      `Authorization: Bearer ${MOCK_WEBHOOK_TOKEN}`,
    );
    await expect(webhooksPage.exampleRequest()).toContainText('"event_id"');
    await expect(webhooksPage.exampleRequest()).not.toContainText("openssl");
    await expect(
      page.getByText(/event_id: it is required for this webhook/),
    ).toBeVisible();

    await page.getByRole("button", { name: "I've copied the token" }).click();
    await expect(
      page.getByRole("heading", { name: "Jira PROJ" }),
    ).toBeVisible();
    await expect(page.getByText("Bearer token", { exact: true })).toBeVisible();
    await expect(page.getByText(MOCK_WEBHOOK_TOKEN)).toHaveCount(0);
  });

  test("rotates a token with token wording and reveals the new one", async ({
    page,
  }) => {
    const webhooksPage = new AgentWebhooksPage(page);

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await webhooksPage.createWebhook("Jira PROJ", { authMode: "token" });
    await page.getByRole("button", { name: "I've copied the token" }).click();

    await page.getByRole("button", { name: "Rotate token" }).click();
    await expect(
      page.getByRole("heading", { name: "Rotate the token?" }),
    ).toBeVisible();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Rotate token" })
      .click();

    await expect(webhooksPage.token()).toHaveValue(MOCK_ROTATED_WEBHOOK_TOKEN);
  });

  test("does not repeat the platform when the connection has the same name", async ({
    page,
  }) => {
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/webhooks/delivery-platforms`,
      (route) =>
        route.fulfill({ json: [{ key: "slack", display_name: "Slack" }] }),
    );
    const webhooksPage = new AgentWebhooksPage(page);

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await page.getByRole("button", { name: "Add webhook" }).click();
    await page.getByRole("combobox", { name: "Deliver results to" }).click();

    await expect(
      page.getByRole("option", { name: "Slack", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("option", { name: "Slack · Slack", exact: true }),
    ).toHaveCount(0);
  });

  test("offers No channel post when no delivery platform is available", async ({
    page,
  }) => {
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/webhooks/delivery-platforms`,
      (route) => route.fulfill({ json: [] }),
    );
    const webhooksPage = new AgentWebhooksPage(page);

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await page.getByRole("button", { name: "Add webhook" }).click();

    await expect(
      page.getByRole("combobox", { name: "Deliver results to" }),
    ).toContainText("None: the Agent replies through its own tools");
    await expect(
      page.getByText(
        /No Slack, Discord, Telegram, or Teams Connection with a default channel is enabled/,
      ),
    ).toBeVisible();
    await expect(
      page.getByText(/The Agent must be up to date before this works/),
    ).toBeVisible();
    await expect(
      page.getByRole("region", { name: "Webhooks" }).getByRole("alert"),
    ).toHaveCount(0);
  });

  test("does not default to No channel post when the channel lookup fails", async ({
    page,
  }) => {
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/webhooks/delivery-platforms`,
      (route) =>
        route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ detail: "boom" }),
        }),
    );
    const webhooksPage = new AgentWebhooksPage(page);

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await page.getByRole("button", { name: "Add webhook" }).click();
    await page.getByLabel("Webhook name").fill("Jira PROJ");

    // The alert means the lookup has settled, so the negative checks below are meaningful.
    await expect(
      page.getByText(/Could not load this Agent.s channels/),
    ).toBeVisible();
    await expect(
      page.getByRole("combobox", { name: "Deliver results to" }),
    ).not.toContainText("None: the Agent replies through its own tools");
    await expect(
      page.getByText(/No Slack, Discord, Telegram, or Teams Connection/),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Create webhook" }),
    ).toBeDisabled();
  });

  test("creates a token webhook with No channel post when no Connection exists", async ({
    page,
  }) => {
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/webhooks/delivery-platforms`,
      (route) => route.fulfill({ json: [] }),
    );
    const webhooksPage = new AgentWebhooksPage(page);
    const created = page.waitForRequest(
      (request) =>
        request.method() === "POST" &&
        request.url().endsWith(`/agents/${MOCK_AGENT_ID}/webhooks`),
    );

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await webhooksPage.createWebhook("Jira PROJ", {
      authMode: "token",
      delivery: /None: the Agent replies/,
    });

    expect((await created).postDataJSON()).toMatchObject({
      auth_mode: "token",
      delivery_platform: null,
    });
    await expect(webhooksPage.token()).toHaveValue(MOCK_WEBHOOK_TOKEN);
    await expect(webhooksPage.exampleRequest()).toContainText(
      `Authorization: Bearer ${MOCK_WEBHOOK_TOKEN}`,
    );

    await page.getByRole("button", { name: "I've copied the token" }).click();
    await expect(
      page.getByRole("heading", { name: "Jira PROJ" }),
    ).toBeVisible();
    await expect(
      page.getByText("No channel post", { exact: true }),
    ).toBeVisible();
    await expect(page.getByText("Bearer token", { exact: true })).toBeVisible();
    await expect(
      page.getByText(/Nothing is posted to a chat channel/),
    ).toBeVisible();
  });

  test("retries a failed submission as a new dispatch generation", async ({
    page,
  }) => {
    const webhooksPage = new AgentWebhooksPage(page);

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await webhooksPage.createWebhook("CI pipeline");
    await webhooksPage.acknowledgeSecretButton().click();

    await webhooksPage.invocation("Not submitted").click();
    await expect(page.getByText("DISPATCH_TRANSPORT_ERROR")).toBeVisible();
    await webhooksPage.retrySubmissionButton().click();

    await expect(page.getByText("Dispatch generation 2")).toBeVisible();
    await expect(page.getByText("native-job-2")).toBeVisible();
    await expect(webhooksPage.retrySubmissionButton()).toHaveCount(0);
  });

  test("hides secret-issuing actions from editors without secret management", async ({
    page,
  }) => {
    const dataSupport = new DataSupport(page);
    await dataSupport.agents.interceptGetAgentRequest({
      body: {
        ...mockAgent,
        allowed_actions: mockAgentAllowedActions.filter(
          (action) => action !== "agent.secret.manage",
        ),
      },
    });
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/webhooks`,
      (route) =>
        route.fulfill({
          json: [
            mockAgentWebhook(MOCK_AGENT_ID, { display_name: "CI pipeline" }),
          ],
        }),
    );
    const webhooksPage = new AgentWebhooksPage(page);

    await webhooksPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await expect(
      page.getByRole("button", { name: /CI pipeline/ }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Add webhook" })).toHaveCount(
      0,
    );

    await page.getByRole("button", { name: /CI pipeline/ }).click();
    await expect(page.getByRole("button", { name: "Edit" })).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Rotate secret" }),
    ).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Remove" })).toHaveCount(0);
  });
});
