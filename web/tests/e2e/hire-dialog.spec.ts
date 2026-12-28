import { expect, test, type Locator, type Page } from "@playwright/test";

import { mockAgent, mockProvisioningError, mockTemplates } from "../pages/data-support/agent-data-support.po";
import {
  mockCustomSkill,
  mockGmailSkill,
  mockJiraSkill,
  mockPlatformSkill,
  mockSharePointSkill,
} from "../pages/data-support/skill-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { DashboardPage } from "../pages/dashboard-page.po";
import { ORG_A_ID } from "../pages/data-support/organization-data-support.po";
import {
  activeOneDriveConnection,
  activeOtherDriveConnection,
  oneDriveEntry,
  otherDriveEntry,
} from "../pages/data-support/sync-provider-data-support.po";

function syncFilesCheckbox(page: Page) {
  return page.getByRole("switch", { name: "Sync files with OneDrive" });
}

async function hirePayload(page: Page, dataSupport: DataSupport) {
  await dataSupport.agents.interceptCreateAgentRequest({
    body: { ...mockAgent, name: "Brandon the Assistant", status: "STOPPED", agent_type: "hermes" },
  });
  await dataSupport.agents.interceptStartAgentRequest();
  await chooseTemplate(page);
  const createRequest = page.waitForRequest(
    (request) => request.url().endsWith("/agents") && request.method() === "POST",
  );
  await page.getByRole("button", { name: "Hire Agent", exact: true }).click();
  return (await createRequest).postDataJSON();
}

const HINT = "Communication connections and integration credentials are configured independently after hiring.";
const POOL_MODELS = [
  {
    value: "litellm/anthropic/claude-sonnet-4-5",
    label: "claude-sonnet-4-5",
    connection: "Anthropic",
    is_default: true,
  },
  { value: "litellm/openrouter/openai/gpt-5-mini", label: "GPT-5 mini", connection: "OpenRouter" },
  { value: "litellm/openrouter/anthropic/claude-sonnet-4.5", label: "Claude Sonnet 4.5", connection: "OpenRouter" },
  { value: "litellm/anthropic/claude-haiku-4-5", label: "claude-haiku-4-5", connection: "Anthropic" },
];

type Box = { x: number; y: number; width: number; height: number };

async function box(locator: Locator): Promise<Box> {
  const found = await locator.boundingBox();
  if (!found) throw new Error("element has no box");
  return found;
}

async function groupNames(menu: Locator): Promise<string[]> {
  return menu.getByRole("group").evaluateAll((groups) => groups.map((group) => group.getAttribute("aria-label") ?? ""));
}

function sameRow(a: Box, b: Box) {
  return a.y < b.y + b.height && b.y < a.y + a.height;
}

async function openHire(page: Page, dataSupport: DataSupport, dashboardPage: DashboardPage, withProvider: boolean) {
  await dataSupport.syncProviders.interceptProviders({
    providers: [withProvider ? oneDriveEntry({ connection: activeOneDriveConnection() }) : oneDriveEntry()],
  });
  await dashboardPage.gotoHireDialog();
  await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
}

async function chooseTemplate(page: Page) {
  await page.getByRole("combobox", { name: "Template", exact: true }).click();
  await page.getByRole("option", { name: "General Purpose · v1" }).click();
}

test.describe("Hire Dialog", () => {
  let dashboardPage: DashboardPage;
  let dataSupport: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    dashboardPage = new DashboardPage(page);
    dataSupport = new DataSupport(page);

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentsRequest();
    await dataSupport.agents.interceptGetAgentHealthRequest();
    await dataSupport.agents.interceptGetTemplatesRequest();
    await dataSupport.agents.interceptGetModelsRequest();
    await dataSupport.agents.interceptNameSuggestionRequest();
  });

  test("hires a headless Agent without communication credentials", async ({ page }) => {
    await dataSupport.agents.interceptCreateAgentRequest({
      body: { ...mockAgent, name: "Brandon the Assistant", status: "STOPPED", agent_type: "hermes" },
    });
    await dataSupport.agents.interceptStartAgentRequest();

    await dashboardPage.gotoHireDialog();
    await expect(page.getByRole("heading", { name: "Build your own agent" })).toBeVisible();
    await expect(
      page.getByText(
        "Communication connections and integration credentials are configured independently after hiring.",
      ),
    ).toBeVisible();
    await expect(page.getByPlaceholder(/xapp-/i)).toHaveCount(0);
    await expect(page.getByPlaceholder(/discord bot token/i)).toHaveCount(0);

    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
    await chooseTemplate(page);
    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
    await expect(page.getByRole("radio", { name: /use organization default/i })).toBeChecked();
    const createRequest = page.waitForRequest(
      (request) => request.url().endsWith("/agents") && request.method() === "POST",
    );
    const startRequest = page.waitForRequest(
      (request) => request.url().endsWith(`/${mockAgent.id}/start`) && request.method() === "POST",
    );
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();

    const payload = (await createRequest).postDataJSON();
    expect(payload).toEqual({
      name: "Brandon the Assistant",
      agent_type: "hermes",
      template_key: "general-purpose",
      template_version: 1,
      approval_mode: "auto",
    });
    await startRequest;
    await expect(page.getByText("Brandon the Assistant was hired successfully.")).toBeVisible();
  });

  test("hires on a specific model picked from the model menu", async ({ page }) => {
    await dataSupport.agents.interceptGetModelsRequest({
      body: [
        { value: "litellm/openrouter/z-ai/glm-5.2", label: "GLM 5.2", is_default: true },
        { value: "litellm/openrouter/openai/gpt-5-mini", label: "GPT-5 mini" },
      ],
    });
    await dashboardPage.gotoHireDialog();
    await page.getByRole("radio", { name: "Choose a specific model" }).check();
    await page.getByRole("button", { name: "Model", exact: true }).click();
    await page.getByPlaceholder("Search models…").fill("mini");
    await page.getByRole("option", { name: "GPT-5 mini" }).click();

    await expect(page.getByRole("option")).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Build your own agent" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Model", exact: true })).toHaveText("GPT-5 mini");
    expect(await hirePayload(page, dataSupport)).toEqual({
      name: "Brandon the Assistant",
      agent_type: "hermes",
      template_key: "general-purpose",
      template_version: 1,
      approval_mode: "auto",
      model: "litellm/openrouter/openai/gpt-5-mini",
    });
  });

  test("groups the model menu by connection, OpenRouter first, and searches across groups", async ({ page }) => {
    await dataSupport.agents.interceptGetModelsRequest({ body: POOL_MODELS });
    await dashboardPage.gotoHireDialog();
    await page.getByRole("radio", { name: "Choose a specific model" }).check();
    await page.getByRole("button", { name: "Model", exact: true }).click();

    const menu = page.getByRole("listbox");
    await expect(menu.getByRole("group")).toHaveCount(2);
    expect(await groupNames(menu)).toEqual(["OpenRouter", "Anthropic"]);
    await expect(menu.getByRole("group", { name: "Anthropic" }).getByRole("option")).toHaveText([
      "claude-haiku-4-5",
      "claude-sonnet-4-5",
    ]);

    await page.getByPlaceholder("Search models…").fill("sonnet");
    expect(await groupNames(menu)).toEqual(["OpenRouter", "Anthropic"]);
    await expect(menu.getByRole("group", { name: "OpenRouter" }).getByRole("option")).toHaveText(["Claude Sonnet 4.5"]);
    await expect(menu.getByRole("group", { name: "Anthropic" }).getByRole("option")).toHaveText(["claude-sonnet-4-5"]);

    await page.getByPlaceholder("Search models…").fill("haiku");
    expect(await groupNames(menu)).toEqual(["Anthropic"]);
    await page.getByRole("option", { name: "claude-haiku-4-5" }).click();

    await expect(page.getByRole("button", { name: "Model", exact: true })).toHaveText("claude-haiku-4-5");
    expect((await hirePayload(page, dataSupport)).model).toEqual("litellm/anthropic/claude-haiku-4-5");
  });

  test("an Agent on another connection reads its connection and model", async ({ page }) => {
    const model = "litellm/anthropic/claude-sonnet-4-5";
    await dataSupport.agents.interceptGetAgentsRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 1,
        items: [{ ...mockAgent, model, effective_model: model, running_model: model }],
      },
    });
    await dashboardPage.goto();

    await expect(page.getByText("anthropic/claude-sonnet-4-5", { exact: true })).toBeVisible();
    await expect(page.getByText(model, { exact: true })).toHaveCount(0);
  });

  test("offers no models when the Organization has none", async ({ page }) => {
    await dashboardPage.gotoHireDialog();
    await page.getByRole("radio", { name: "Choose a specific model" }).click();

    await expect(page.getByRole("radio", { name: /use organization default/i })).toBeChecked();
    await expect(page.getByRole("button", { name: "Model", exact: true })).toHaveCount(0);
    await expect(page.getByText("GLM 5.2")).toHaveCount(0);
    await expect(page.getByText("GPT-5 mini")).toHaveCount(0);
  });

  test("offers file sync, on by default, when a connected provider syncs files", async ({ page }) => {
    await dataSupport.syncProviders.interceptProviders({
      providers: [oneDriveEntry({ connection: activeOneDriveConnection() })],
    });
    await dashboardPage.gotoHireDialog();

    await expect(syncFilesCheckbox(page)).toBeChecked();
    expect(await hirePayload(page, dataSupport)).toEqual({
      name: "Brandon the Assistant",
      agent_type: "hermes",
      template_key: "general-purpose",
      template_version: 1,
      approval_mode: "auto",
    });
  });

  test("hires with file sync off when it is unchecked", async ({ page }) => {
    await dataSupport.syncProviders.interceptProviders({
      providers: [oneDriveEntry({ connection: activeOneDriveConnection() })],
    });
    await dashboardPage.gotoHireDialog();

    await syncFilesCheckbox(page).click();

    expect(await hirePayload(page, dataSupport)).toEqual({
      name: "Brandon the Assistant",
      agent_type: "hermes",
      template_key: "general-purpose",
      template_version: 1,
      approval_mode: "auto",
      file_sync_enabled: false,
    });
  });

  test("offers no file sync without a connected provider that syncs files", async ({ page }) => {
    await dataSupport.syncProviders.interceptProviders({
      providers: [oneDriveEntry(), otherDriveEntry({ connection: activeOtherDriveConnection() })],
    });
    await dashboardPage.gotoHireDialog();

    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
    await expect(page.getByRole("switch", { name: /^Sync files with/ })).toHaveCount(0);
  });

  test("puts the hint beside Command approval without a sync provider", async ({ page }) => {
    await openHire(page, dataSupport, dashboardPage, false);

    const hint = await box(page.getByText(HINT));
    const approval = await box(page.getByRole("combobox", { name: "Command approval" }));
    const name = await box(dashboardPage.agentNameInput());

    expect(sameRow(hint, approval)).toBe(true);
    expect(hint.width).toBeLessThan(name.width * 1.5);
  });

  test("puts the hint on its own full row below the sync toggle", async ({ page }) => {
    await openHire(page, dataSupport, dashboardPage, true);

    const hint = await box(page.getByText(HINT));
    const toggle = await box(syncFilesCheckbox(page));
    const name = await box(dashboardPage.agentNameInput());

    expect(hint.y).toBeGreaterThan(toggle.y + toggle.height);
    expect(hint.width).toBeGreaterThan(name.width * 1.5);
  });

  test("preserves manual edits when selecting a template", async ({ page }) => {
    await dashboardPage.gotoHireDialog();
    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
    await dashboardPage.agentNameInput().fill("My teammate");
    await dashboardPage.chooseHireTemplate("General Purpose · v1");
    await expect(dashboardPage.agentNameInput()).toHaveValue("My teammate");
    await dashboardPage.agentNameInput().fill("");
    await expect(page.getByRole("button", { name: "Hire Agent", exact: true })).toBeDisabled();
  });

  test("updates the generated suffix for a different template", async () => {
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 2,
        items: [mockTemplates[0], { ...mockTemplates[0], template_key: "reviewer", template_name: "PR Reviewer" }],
      },
    });
    await dashboardPage.gotoHireDialog();
    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
    await dashboardPage.chooseHireTemplate("PR Reviewer · v1");
    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the PR Reviewer");
    await dashboardPage.chooseHireTemplate("General Purpose · v1");
    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
  });

  test("allows manual naming when suggestion retrieval fails", async ({ page }) => {
    await dataSupport.agents.interceptNameSuggestionRequest({ status: 503 });
    await dashboardPage.gotoHireDialog();
    await expect(dashboardPage.nameSuggestionError()).toBeVisible();
    await dashboardPage.agentNameInput().fill("My assistant");
    await dashboardPage.chooseHireTemplate("General Purpose · v1");
    await expect(page.getByRole("button", { name: "Hire Agent", exact: true })).toBeEnabled();
    await dataSupport.agents.interceptNameSuggestionRequest({ firstName: "Andy" });
    await dashboardPage.retryNameSuggestion();
    await expect(dashboardPage.nameSuggestionError()).toHaveCount(0);
    await expect(dashboardPage.agentNameInput()).toHaveValue("My assistant");
  });

  test("keeps an open suggestion stable and fetches a fresh one after cancellation", async () => {
    await dashboardPage.gotoHireDialog();
    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
    await dataSupport.agents.interceptNameSuggestionRequest({ firstName: "Benny" });
    await dashboardPage.chooseHireTemplate("General Purpose · v1");
    await expect(dashboardPage.agentNameInput()).toHaveValue("Brandon the Assistant");
    await dashboardPage.closeHireDialog();
    await dashboardPage.openHireCard();
    await expect(dashboardPage.agentNameInput()).toHaveValue("Benny the Assistant");
  });

  test("names a repository list by its label and describes it with its hint", async ({ page }) => {
    const githubSkill = {
      id: mockPlatformSkill.id,
      name: mockPlatformSkill.name,
      source: mockPlatformSkill.source,
      required_providers: mockPlatformSkill.requiredProviders,
      tools_pointer: mockPlatformSkill.toolsPointer,
      required: true,
      created_at: mockPlatformSkill.createdAt,
      updated_at: mockPlatformSkill.updatedAt,
      group_key: null,
    };
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: { page: 1, page_size: 50, total: 1, items: [{ ...mockTemplates[0], required_skills: [githubSkill] }] },
    });
    await dataSupport.skills.interceptGetSkillsRequest({ body: [mockPlatformSkill] });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);

    await expect(
      page.getByRole("textbox", { name: "Repositories (optional)", exact: true }),
    ).toHaveAccessibleDescription(/Leave empty to allow access to any repository/);
    await expect(page.getByRole("textbox", { name: "Owner / Org", exact: true })).toBeVisible();
    await expect(page.getByLabel("Personal access token", { exact: true })).toBeVisible();
  });

  test("configures template-required skill credentials before creating the Agent", async ({ page }) => {
    const jiraRequiredSkill = {
      id: mockJiraSkill.id,
      name: mockJiraSkill.name,
      source: mockJiraSkill.source,
      required_providers: mockJiraSkill.requiredProviders,
      tools_pointer: mockJiraSkill.toolsPointer,
      required: true,
      created_at: mockJiraSkill.createdAt,
      updated_at: mockJiraSkill.updatedAt,
      group_key: null,
    };
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 1,
        items: [{ ...mockTemplates[0], required_skills: [jiraRequiredSkill] }],
      },
    });
    await dataSupport.skills.interceptGetSkillsRequest({ body: [mockJiraSkill] });
    await dataSupport.agents.interceptCreateAgentRequest({
      body: { ...mockAgent, name: "Brandon the Assistant", status: "STOPPED", agent_type: "hermes" },
    });
    await dataSupport.agents.interceptStartAgentRequest();

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);
    await expect(page.getByText("Template skills and credentials")).toBeVisible();
    await expect(page.getByText("jira", { exact: true })).toBeVisible();

    await page.getByRole("textbox", { name: "Site URL", exact: true }).fill("https://acme.atlassian.net");
    await page
      .getByRole("group", { name: "Authentication Type", exact: true })
      .getByRole("radio", { name: "Non-scoped token" })
      .check();
    await page.getByRole("textbox", { name: "Email", exact: true }).fill("user@example.com");
    await page.getByLabel("API token", { exact: true }).fill("jira-token");

    const createRequest = page.waitForRequest(
      (request) => request.url().endsWith("/agents") && request.method() === "POST",
    );
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();
    const payload = (await createRequest).postDataJSON();

    expect(payload.skill_ids).toEqual([mockJiraSkill.id]);
    expect(payload.secrets).toEqual([
      {
        provider: "jira",
        content: {
          site_url: "https://acme.atlassian.net",
          use_scoped_token: false,
          email: "user@example.com",
          api_token: "jira-token",
        },
      },
    ]);
  });

  test("shows the selected template's description", async ({ page }) => {
    const description = "Requires Google Workspace with Gmail selected.";
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: { page: 1, page_size: 50, total: 1, items: [{ ...mockTemplates[0], description }] },
    });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);

    await expect(page.getByText(description, { exact: true })).toBeVisible();
  });

  test.describe("Connecting Google", () => {
    const FAKE_GOOGLE_URL = "https://accounts.example.test/consent?state=the-state";
    const CALLBACK_PATH = "/api/v1/integrations/google/callback";
    const WAITING_TEXT = "Finish signing in in the Google window.";
    const CONNECTED_TEXT = "✓ Connected as someone@example.com";
    const FAILED_TEXT = "Google authentication failed";

    async function mockGoogle(page: Page, authorizeUrl: string) {
      const tokenCodes: unknown[] = [];
      await page.route("**/api/v1/integrations/google/authorize-url*", async (route) => {
        await route.fulfill({ json: { authorize_url: authorizeUrl } });
      });
      await page.route("**/api/v1/integrations/google/token", async (route) => {
        tokenCodes.push((route.request().postDataJSON() as { code: unknown }).code);
        await route.fulfill({
          json: {
            refresh_token: "the-refresh-token",
            email: "someone@example.com",
            granted_scopes: ["openid", "https://www.googleapis.com/auth/gmail.readonly"],
          },
        });
      });
      return tokenCodes;
    }

    async function mockCallback(page: Page, script: string) {
      await page.context().route(`**${CALLBACK_PATH}*`, async (route) => {
        await route.fulfill({ contentType: "text/html", body: `<script>${script}</script>` });
      });
    }

    async function mockGoogleCuttingThePopupLink(page: Page, nextUrl: string | null) {
      const redirect = nextUrl ? `setTimeout(() => { location.href = ${JSON.stringify(nextUrl)}; }, 2000);` : "";
      await page.context().route("https://accounts.example.test/**", async (route) => {
        await route.fulfill({
          contentType: "text/html",
          headers: { "Cross-Origin-Opener-Policy": "same-origin" },
          body: `<script>${redirect}</script>`,
        });
      });
    }

    async function openGoogleForm(page: Page) {
      const googleSkill = {
        id: mockJiraSkill.id,
        name: "Google Workspace",
        source: mockJiraSkill.source,
        required_providers: ["google_workspace"],
        tools_pointer: null,
        required: true,
        created_at: mockJiraSkill.createdAt,
        updated_at: mockJiraSkill.updatedAt,
        group_key: null,
      };
      await dataSupport.agents.interceptGetTemplatesRequest({
        body: { page: 1, page_size: 50, total: 1, items: [{ ...mockTemplates[0], required_skills: [googleSkill] }] },
      });
      await dataSupport.skills.interceptGetSkillsRequest({ body: [mockCustomSkill] });
      await dashboardPage.gotoHireDialog();
      await chooseTemplate(page);
      await page.getByRole("checkbox", { name: "Gmail" }).check();
      await page.getByRole("radio", { name: "Read-only" }).check();
      await expect(page.getByLabel("Client JSON", { exact: true })).toHaveAccessibleDescription(
        "Reads the client ID and secret out of the downloaded file.",
      );
      await page.getByRole("textbox", { name: "Client ID", exact: true }).fill("own.apps.googleusercontent.com");
      await page.getByLabel("Client secret", { exact: true }).fill("GOCSPX-secret");
    }

    function authenticateButton(page: Page) {
      return page.getByRole("button", { name: "Authenticate with Google" });
    }

    test("keeps waiting when Google cuts the popup link, then connects", async ({ page }) => {
      await openGoogleForm(page);
      const origin = new URL(page.url()).origin;
      const tokenCodes = await mockGoogle(page, FAKE_GOOGLE_URL);
      await mockGoogleCuttingThePopupLink(page, `${origin}${CALLBACK_PATH}?code=the-code&state=the-state`);
      await mockCallback(
        page,
        `new BroadcastChannel("google-oauth").postMessage({ type: "google-oauth", provider: "google_workspace", code: "the-code", state: "the-state" }); window.close();`,
      );

      await authenticateButton(page).click();

      await expect(page.getByText(WAITING_TEXT)).toBeVisible();
      await expect(page.getByText(FAILED_TEXT)).toHaveCount(0);
      await expect(page.getByText(CONNECTED_TEXT)).toBeVisible({ timeout: 10_000 });
      await expect(page.getByText(WAITING_TEXT)).toHaveCount(0);
      expect(tokenCodes).toEqual(["the-code"]);
    });

    test("shows a Google denial that arrives after the popup link was cut", async ({ page }) => {
      await openGoogleForm(page);
      const origin = new URL(page.url()).origin;
      const tokenCodes = await mockGoogle(page, FAKE_GOOGLE_URL);
      await mockGoogleCuttingThePopupLink(page, `${origin}${CALLBACK_PATH}?error=access_denied&state=the-state`);
      await mockCallback(
        page,
        `new BroadcastChannel("google-oauth").postMessage({ type: "google-oauth", provider: "google_workspace", error: "Google authorization was denied or failed (access_denied).", state: "the-state" }); window.close();`,
      );

      await authenticateButton(page).click();

      await expect(page.getByText("Google authorization was denied or failed (access_denied).")).toBeVisible({
        timeout: 10_000,
      });
      await expect(authenticateButton(page)).toBeEnabled();
      expect(tokenCodes).toEqual([]);
    });

    test("ignores a result from another sign-in and can be cancelled", async ({ page }) => {
      const tokenCodes = await mockGoogle(page, FAKE_GOOGLE_URL);
      await mockGoogleCuttingThePopupLink(page, null);
      await openGoogleForm(page);

      await authenticateButton(page).click();
      await expect(page.getByText(WAITING_TEXT)).toBeVisible();

      await page.evaluate(() => {
        new BroadcastChannel("google-oauth").postMessage({
          type: "google-oauth",
          code: "other-code",
          state: "other-state",
        });
      });
      await page.waitForTimeout(300);
      expect(tokenCodes).toEqual([]);
      await expect(page.getByText(WAITING_TEXT)).toBeVisible();

      await page.getByRole("button", { name: "Cancel sign-in" }).click();

      await expect(authenticateButton(page)).toBeEnabled();
      await expect(page.getByText(WAITING_TEXT)).toHaveCount(0);
      await expect(page.getByText(FAILED_TEXT)).toHaveCount(0);
    });

    test("stops waiting when the sign-in times out", async ({ page }) => {
      await page.clock.install();
      await mockGoogle(page, FAKE_GOOGLE_URL);
      await mockGoogleCuttingThePopupLink(page, null);
      await openGoogleForm(page);

      await authenticateButton(page).click();
      await expect(page.getByText(WAITING_TEXT)).toBeVisible();
      await page.clock.fastForward("10:01");

      await expect(page.getByText("Google sign-in timed out. Please try again.")).toBeVisible();
      await expect(authenticateButton(page)).toBeEnabled();
    });

    test("connects through the popup link when it stays intact", async ({ page }) => {
      await openGoogleForm(page);
      const origin = new URL(page.url()).origin;
      const tokenCodes = await mockGoogle(page, `${origin}${CALLBACK_PATH}?code=the-code&state=the-state`);
      await mockCallback(
        page,
        `window.opener.postMessage({ type: "google-oauth", provider: "google_workspace", code: "the-code", state: "the-state" }, window.location.origin); window.close();`,
      );

      await authenticateButton(page).click();

      await expect(page.getByText(CONNECTED_TEXT)).toBeVisible({ timeout: 10_000 });
      await expect(page.getByText(FAILED_TEXT)).toHaveCount(0);
      expect(tokenCodes).toEqual(["the-code"]);
    });
  });

  test("keeps standalone template-required skills in the required section", async ({ page }) => {
    const jiraRequiredSkill = {
      id: mockJiraSkill.id,
      name: mockJiraSkill.name,
      source: mockJiraSkill.source,
      required_providers: mockJiraSkill.requiredProviders,
      tools_pointer: mockJiraSkill.toolsPointer,
      required: true,
      created_at: mockJiraSkill.createdAt,
      updated_at: mockJiraSkill.updatedAt,
      group_key: null,
    };
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 1,
        items: [{ ...mockTemplates[0], required_skills: [jiraRequiredSkill] }],
      },
    });
    await dataSupport.skills.interceptGetSkillsRequest({
      body: [mockJiraSkill, mockCustomSkill],
    });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);

    const requiredSection = page.getByRole("region", { name: "Required by template" });
    await expect(requiredSection).toBeVisible();
    await expect(requiredSection.getByText("Jira", { exact: true })).toBeVisible();
    await expect(requiredSection.getByText("my-tool", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Additional skills" })).toBeVisible();
    await expect(page.getByText("my-tool", { exact: true })).toBeVisible();
  });

  test("lets a keyboard choose an additional skill", async ({ page }) => {
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 1,
        items: [
          {
            ...mockTemplates[0],
            required_skills: [
              {
                id: mockJiraSkill.id,
                name: mockJiraSkill.name,
                source: mockJiraSkill.source,
                required_providers: mockJiraSkill.requiredProviders,
                tools_pointer: mockJiraSkill.toolsPointer,
                required: true,
                created_at: mockJiraSkill.createdAt,
                updated_at: mockJiraSkill.updatedAt,
                group_key: null,
              },
            ],
          },
        ],
      },
    });
    await dataSupport.skills.interceptGetSkillsRequest({ body: [mockJiraSkill, mockCustomSkill] });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);

    const skill = page.getByRole("checkbox", { name: /my-tool/ });
    await expect(skill).not.toBeChecked();
    await skill.focus();
    await page.keyboard.press("Space");
    await expect(skill).toBeChecked();
  });

  test("does not offer a skill that needs Gmail sign-in", async ({ page }) => {
    const jiraRequiredSkill = {
      id: mockJiraSkill.id,
      name: mockJiraSkill.name,
      source: mockJiraSkill.source,
      required_providers: mockJiraSkill.requiredProviders,
      tools_pointer: mockJiraSkill.toolsPointer,
      required: true,
      created_at: mockJiraSkill.createdAt,
      updated_at: mockJiraSkill.updatedAt,
      group_key: null,
    };
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 1,
        items: [{ ...mockTemplates[0], required_skills: [jiraRequiredSkill] }],
      },
    });
    await dataSupport.skills.interceptGetSkillsRequest({ body: [mockJiraSkill, mockCustomSkill, mockGmailSkill] });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);

    await expect(page.getByRole("heading", { name: "Additional skills" })).toBeVisible();
    await expect(page.getByText("my-tool", { exact: true })).toBeVisible();
    await expect(page.getByText(mockGmailSkill.name, { exact: true })).toHaveCount(0);
  });

  test("explains that a template requiring SharePoint can't be hired yet", async ({ page }) => {
    const sharePointRequiredSkill = {
      id: mockSharePointSkill.id,
      name: mockSharePointSkill.name,
      source: mockSharePointSkill.source,
      required_providers: mockSharePointSkill.requiredProviders,
      tools_pointer: mockSharePointSkill.toolsPointer,
      required: true,
      created_at: mockSharePointSkill.createdAt,
      updated_at: mockSharePointSkill.updatedAt,
      group_key: null,
    };
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 1,
        items: [{ ...mockTemplates[0], required_skills: [sharePointRequiredSkill] }],
      },
    });
    await dataSupport.skills.interceptGetSkillsRequest({ body: [mockSharePointSkill] });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);

    await expect(page.getByText("needs the agent to exist first", { exact: false })).toBeVisible();
    await expect(page.getByText("connected after hiring", { exact: false })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Hire Agent", exact: true })).toBeDisabled();
  });

  test("shows credential validation failures as alerts inside the credential form", async ({ page }) => {
    const jiraRequiredSkill = {
      id: mockJiraSkill.id,
      name: mockJiraSkill.name,
      source: mockJiraSkill.source,
      required_providers: mockJiraSkill.requiredProviders,
      tools_pointer: mockJiraSkill.toolsPointer,
      required: true,
      created_at: mockJiraSkill.createdAt,
      updated_at: mockJiraSkill.updatedAt,
      group_key: null,
    };
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: {
        page: 1,
        page_size: 50,
        total: 1,
        items: [{ ...mockTemplates[0], required_skills: [jiraRequiredSkill] }],
      },
    });
    await dataSupport.skills.interceptGetSkillsRequest({ body: [mockJiraSkill] });
    await dataSupport.agents.interceptCreateAgentRequest({
      status: 400,
      detail: "Invalid email or API token",
    });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);
    await expect(page.getByText("Template skills and credentials")).toBeVisible();

    await page.getByPlaceholder("https://your-domain.atlassian.net").fill("https://acme.atlassian.net");
    await page.getByText("Non-scoped token", { exact: true }).click();
    await page.getByPlaceholder("you@example.com").fill("user@example.com");
    await page.locator('input[type="password"]').fill("jira-token");
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();

    const credentialsSection = page.locator("section").filter({ hasText: "Template skills and credentials" });
    await expect(credentialsSection.getByRole("alert")).toContainText("Invalid email or API token");
    await expect(page.locator("footer").getByRole("alert")).toHaveCount(0);
  });

  test("allows choosing a runtime independently of communication platforms", async ({ page }) => {
    await dataSupport.agents.interceptCreateAgentRequest({
      body: { ...mockAgent, name: "Brandon the Assistant", status: "STOPPED", agent_type: "openclaw" },
    });
    await dataSupport.agents.interceptStartAgentRequest();

    await dashboardPage.gotoHireDialog();
    await page.getByRole("combobox", { name: "Command approval", exact: true }).click();
    await page.getByRole("option", { name: "Manual" }).click();

    const runtime = page.getByRole("radiogroup", { name: "Runtime" });
    const hermes = runtime.getByRole("radio", { name: "Hermes", exact: true });
    const openclaw = runtime.getByRole("radio", { name: "OpenClaw", exact: true });
    // The form takes focus again a moment after the list above closes.
    await expect(async () => {
      await hermes.focus();
      await expect(hermes).toBeFocused({ timeout: 500 });
    }).toPass();
    await hermes.press("ArrowRight");
    await expect(openclaw).toBeChecked();
    await expect(openclaw).toBeFocused();
    await openclaw.press("ArrowLeft");
    await expect(hermes).toBeChecked();
    await expect(hermes).toBeFocused();
    await hermes.press("ArrowRight");
    await chooseTemplate(page);

    const createRequest = page.waitForRequest(
      (request) => request.url().endsWith("/agents") && request.method() === "POST",
    );
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();

    const payload = (await createRequest).postDataJSON();
    expect(payload).toMatchObject({
      agent_type: "openclaw",
      template_key: "general-purpose",
      approval_mode: "manual",
    });
  });

  test("names each field by its label and describes it with its hint", async ({ page }) => {
    await dashboardPage.gotoHireDialog();
    const dialog = page.getByRole("dialog");

    // A click on a label reaches the field it names.
    await dialog.getByText("Agent name", { exact: true }).click();
    await expect(dashboardPage.agentNameInput()).toBeFocused();
    await expect(dialog.getByRole("combobox", { name: "Template", exact: true })).toHaveAccessibleDescription(
      "Communication connections do not belong to templates or runtimes.",
    );
    // A field of several controls is a group named by its label.
    await expect(dialog.getByRole("group", { name: "Model", exact: true })).toContainText("Use organization default");
  });

  test("offers Command approval, starting on Automatic, for both runtimes", async ({ page }) => {
    await dashboardPage.gotoHireDialog();
    const approval = page.getByRole("combobox", { name: "Command approval", exact: true });
    const hint = page.getByText("For now OpenClaw can't ask in Workflows");
    await expect(approval).toHaveText("Automatic");

    await page
      .getByRole("radiogroup", { name: "Runtime" })
      .getByRole("radio", { name: "OpenClaw", exact: true })
      .click();

    await expect(approval).toHaveText("Automatic");
    await expect(hint).toHaveCount(0);
    await approval.click();
    await page.getByRole("option", { name: "Manual" }).click();
    await expect(hint).toBeVisible();
    await page.getByRole("radiogroup", { name: "Runtime" }).getByRole("radio", { name: "Hermes", exact: true }).click();
    await expect(hint).toHaveCount(0);
  });

  test("keeps hire disabled until a template is selected", async ({ page }) => {
    await dashboardPage.gotoHireDialog();
    await expect(page.getByRole("button", { name: "Hire Agent", exact: true })).toBeDisabled();
    await chooseTemplate(page);
    await expect(page.getByRole("button", { name: "Hire Agent", exact: true })).toBeEnabled();
  });

  test("shows create failures and does not start an Agent", async ({ page }) => {
    await dataSupport.agents.interceptCreateAgentRequest({
      status: 409,
      detail: "An Agent named Aria already exists",
    });
    let startRequests = 0;
    await page.route("**/api/v1/organizations/*/agents/*/start", async (route) => {
      startRequests += 1;
      await route.abort();
    });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();

    await expect(page.getByText("An Agent named Aria already exists")).toBeVisible();
    expect(startRequests).toBe(0);
  });

  test("a start refused by the cluster explains itself and says the Agent exists", async ({ page }) => {
    await dataSupport.agents.interceptCreateAgentRequest({
      body: { ...mockAgent, name: "Aria", status: "STOPPED" },
    });
    await dataSupport.agents.interceptStartAgentRequest({
      status: 503,
      detail: mockProvisioningError,
    });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();

    const alert = page.getByTestId("hire-provisioning-error");
    await expect(alert).toBeVisible();
    await expect(alert).toContainText("Namespace quota exhausted");
    await expect(alert).toContainText("run out of resource quota");
    await expect(alert).toContainText("requests.storage: requested 1Gi");
    // Creation succeeded before the start failed, so the Agent is on the team page.
    await expect(page.getByText("Aria was created and is waiting on your team page.")).toBeVisible();
    await expect(page.getByText("Request failed with status code")).toHaveCount(0);
  });

  test("retrying a failed hire starts the created Agent instead of creating a second", async ({ page }) => {
    let createRequests = 0;
    await page.route("**/api/v1/organizations/*/agents", async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      createRequests += 1;
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({ ...mockAgent, name: "Aria", status: "STOPPED" }),
      });
    });
    await dataSupport.agents.interceptStartAgentRequest({
      status: 503,
      detail: mockProvisioningError,
    });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();
    await expect(page.getByTestId("hire-provisioning-error")).toBeVisible();
    expect(createRequests).toBe(1);

    const retry = page.getByRole("button", { name: "Start again", exact: true });
    await expect(retry).toBeVisible();

    const startRetry = page.waitForRequest(
      (request) => request.url().includes("/start") && request.method() === "POST",
    );
    await retry.click();
    await startRetry;

    expect(createRequests).toBe(1);
  });

  test("hides the creation form once the Agent exists", async ({ page }) => {
    await dataSupport.agents.interceptCreateAgentRequest({
      body: { ...mockAgent, name: "Aria", status: "STOPPED" },
    });
    await dataSupport.agents.interceptStartAgentRequest({
      status: 503,
      detail: mockProvisioningError,
    });

    await dashboardPage.gotoHireDialog();
    await chooseTemplate(page);
    await page.getByRole("button", { name: "Hire Agent", exact: true }).click();
    await expect(page.getByTestId("hire-provisioning-error")).toBeVisible();

    // The Agent is persisted with the submitted configuration, so an edit here would
    // promise a change the retry cannot apply.
    await expect(page.getByRole("combobox")).toHaveCount(0);
    await expect(page.getByRole("textbox")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Start again", exact: true })).toBeEnabled();
    await expect(page.getByRole("button", { name: "Cancel", exact: true })).toBeEnabled();
  });
  for (const scenario of [
    {
      label: "a precondition error",
      response: { status: 400, detail: "Google Workspace is missing a client id/secret" },
      message: "Google Workspace is missing a client id/secret",
    },
    {
      label: "a lifecycle conflict",
      response: { status: 409, detail: "Lifecycle operation already in progress" },
      message: "Lifecycle operation already in progress",
    },
    { label: "a network error", response: { networkError: true }, message: "Network Error" },
  ]) {
    test(`shows ${scenario.label} after creating an Agent with credentials`, async ({ page }) => {
      const jiraRequiredSkill = {
        id: mockJiraSkill.id,
        name: mockJiraSkill.name,
        source: mockJiraSkill.source,
        required_providers: mockJiraSkill.requiredProviders,
        tools_pointer: mockJiraSkill.toolsPointer,
        required: true,
        created_at: mockJiraSkill.createdAt,
        updated_at: mockJiraSkill.updatedAt,
        group_key: null,
      };
      await dataSupport.agents.interceptGetTemplatesRequest({
        body: {
          page: 1,
          page_size: 50,
          total: 1,
          items: [{ ...mockTemplates[0], required_skills: [jiraRequiredSkill] }],
        },
      });
      await dataSupport.skills.interceptGetSkillsRequest({ body: [mockJiraSkill] });
      await dataSupport.agents.interceptCreateAgentRequest({
        body: { ...mockAgent, name: "Aria", status: "STOPPED", agent_type: "hermes" },
      });
      await dataSupport.agents.interceptStartAgentRequest(scenario.response);

      await dashboardPage.gotoHireDialog();
      await chooseTemplate(page);
      await expect(page.getByText("Template skills and credentials")).toBeVisible();
      await expect(page.getByText("jira", { exact: true })).toBeVisible();

      await page.getByPlaceholder("https://your-domain.atlassian.net").fill("https://acme.atlassian.net");
      await page.getByText("Non-scoped token", { exact: true }).click();
      await page.getByPlaceholder("you@example.com").fill("user@example.com");
      await page.locator('input[type="password"]').fill("jira-token");

      const createRequest = page.waitForRequest(
        (request) => request.url().endsWith("/agents") && request.method() === "POST",
      );
      await page.getByRole("button", { name: "Hire Agent", exact: true }).click();
      const payload = (await createRequest).postDataJSON();

      expect(payload.secrets).toHaveLength(1);
      await expect(page.getByRole("button", { name: "Start again", exact: true })).toBeVisible();
      await expect(page.getByRole("alert").filter({ hasText: "Could not start Agent" })).toContainText(
        scenario.message,
      );
      await expect(page.getByText("Aria was created and is waiting on your team page.")).toBeVisible();
    });
  }
});

test.describe("An organization at its Agent limit", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("is told before the form", async ({ page }) => {
    const dashboardPage = new DashboardPage(page);
    const dataSupport = new DataSupport(page);
    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.organizations.interceptGetOrganization({
      organization: {
        id: ORG_A_ID,
        created_at: "2024-01-01T00:00:00Z",
        updated_at: "2024-01-01T00:00:00Z",
        name: "AAI Labs",
        allowed_models: ["*"],
        is_trial: false,
        agent_limit: 1,
        agent_limit_reached: true,
      },
    });
    // One Agent already: the default list.
    await dataSupport.agents.interceptGetAgentsRequest();
    await dataSupport.agents.interceptGetAgentHealthRequest();

    await dashboardPage.gotoHireDialog();

    await expect(page.getByRole("heading", { name: "Your organization has all its agents" })).toBeVisible();
    await expect(page.getByText("This organization can have 1 agent.")).toBeVisible();
    await expect(dashboardPage.agentNameInput()).toHaveCount(0);
  });
});
