import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import {
  MOCK_CUSTOM_SKILL_ID,
  MOCK_JIRA_SKILL_ID,
  MOCK_SHAREPOINT_SKILL_ID,
  mockCustomSkill,
  mockGmailSkill,
  mockSharePointSkill,
} from "../pages/data-support/skill-data-support.po";
import { mockCommunicationConnection } from "../fixtures/communication-connections";
import { AgentConfigurationPage } from "../pages/agent-configuration-page.po";
import {
  MOCK_AGENT_ID,
  mockAgent,
  mockAgentConfiguration,
  mockAgentOverrideDraft,
  mockAgentOverrideVersion,
  mockAgentTemplate,
} from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { mockTemplateCheck, mockTemplateConflict } from "../pages/data-support/platform-template-data-support.po";
import { activeOneDriveConnection, oneDriveEntry } from "../pages/data-support/sync-provider-data-support.po";
import { scrollPage } from "../support/page-scroll";

const filesAreSent = "It sends the Template's files to the model provider.";

test.describe("Agent configuration page", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("shows a useful alert when the Agent is in an error state", async ({ page }) => {
    const dataSupport = new DataSupport(page);

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "ERROR" },
    });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.agents.interceptGetAgentHealthRequest({
      body: {
        status: "error",
        reason: "The runtime could not load the selected configuration.",
      },
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/agents/${MOCK_AGENT_ID}/configuration`);

    const alert = page.locator('[data-slot="alert"]');
    await expect(alert).toContainText("Agent needs attention");
    await expect(alert).toContainText("could not load the selected configuration");
    await expect(alert.getByRole("link", { name: "View Agent logs" })).toBeVisible();
  });

  test("keeps a running Agent's status current in the path bar", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);

    await page.clock.install();
    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: mockAgent });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.agents.interceptGetTemplatesRequest();
    await dataSupport.agents.interceptGetTemplateVersionsRequest();
    await dataSupport.agents.interceptGetAgentHealthRequest({ body: { status: "initializing" } });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    const chip = page.getByTestId("agent-runtime-chip");
    await expect(chip).toContainText("Initializing");

    // The runtime finished starting while this page was open.
    await dataSupport.agents.interceptGetAgentHealthRequest({ body: { status: "ok" } });
    await page.clock.runFor(10_000);
    await expect(chip).toContainText("Working");
  });

  test("keeps the selected tab in the URL and restores it on refresh", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: mockAgent });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.agents.interceptGetTemplatesRequest();
    await dataSupport.agents.interceptGetTemplateVersionsRequest();

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await expect(configurationPage.profileHeading()).toBeVisible();

    await configurationPage.sectionLink("Agent-owned override").click();
    await expect(page).toHaveURL(/section=override/);

    await page.reload();
    await expect(page.getByRole("heading", { name: "No active override" })).toBeVisible();
    await expect(page).toHaveURL(/section=override/);
  });

  test("creates, saves, publishes, and selects an Agent-owned override", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    let currentAgent: Record<string, unknown> = { ...mockAgent, status: "STOPPED" };
    let draft = { ...mockAgentOverrideDraft };
    let configuration: Record<string, unknown> = {
      ...mockAgentConfiguration,
      active: { ...mockAgentConfiguration.active },
      shared_versions: [mockAgentConfiguration.active],
      override_versions: [],
    };

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await dataSupport.agents.interceptGetTemplatesRequest();
    await dataSupport.agents.interceptGetTemplateVersionsRequest();

    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentAgent) });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(configuration) });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration/draft`, async (route) => {
      if (route.request().method() === "POST") {
        configuration = { ...configuration, draft };
        await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(draft) });
        return;
      }
      if (route.request().method() === "PATCH") {
        const body = route.request().postDataJSON() as Record<string, unknown>;
        draft = {
          ...draft,
          soul_md: (body.soul_md as string | undefined) ?? draft.soul_md,
          template_name: (body.template_name as string | undefined) ?? draft.template_name,
          updated_at: "2026-05-14T09:16:00Z",
        };
        configuration = { ...configuration, draft };
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(draft) });
        return;
      }
      await route.fallback();
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration/draft/publish`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      configuration = { ...configuration, draft: null, override_versions: [mockAgentOverrideVersion] };
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify(mockAgentOverrideVersion),
      });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration/select`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      const body = route.request().postDataJSON() as Record<string, unknown>;
      expect(body.selection_type).toBe("override");
      expect(body.override_version).toBe(1);
      expect(body.template_key).toBeUndefined();
      expect(body.template_version).toBeUndefined();
      currentAgent = { ...currentAgent, template_pin_type: "override", override_version: 1 };
      configuration = {
        ...configuration,
        active: { ...mockAgentOverrideVersion, state: "active" },
      };
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentAgent) });
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);

    await expect(configurationPage.profileHeading()).toBeVisible();
    await expect(page.getByRole("heading", { name: "Runtime & deployment" })).toBeVisible();

    await configurationPage.sectionLink("Agent-owned override").click();
    await expect(page.getByRole("heading", { name: "No active override" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Edit", exact: true })).toHaveCount(0);
    await configurationPage.startDraftButton().click();
    await expect(configurationPage.draftHeading()).toBeVisible();

    await configurationPage.artifact("SOUL.md").last().fill("# Agent-specific soul");
    await expect(configurationPage.saveDraftButton()).toBeEnabled();
    await configurationPage.saveDraftButton().click();
    await expect(page.getByRole("heading", { name: "Override draft" })).toBeVisible();
    await expect(configurationPage.saveDraftButton()).toHaveCount(0);

    await configurationPage.publishButton().click();
    await expect(configurationPage.publishConfirmButton()).toBeVisible();
    await configurationPage.publishConfirmButton().click();
    await expect(page.getByRole("heading", { name: "Published override history" })).toBeVisible();
    await expect(
      page.getByText("A private Agent-owned configuration based on the source template below."),
    ).toBeVisible();
    await expect(page.getByText("Published by")).toBeVisible();
    await expect(page.getByText("Template key").last()).toBeVisible();
    await configurationPage.sectionLink("Template selection").click();
    await configurationPage.versionSelect().click();
    await page.getByRole("option", { name: /Maya.*v1.*Agent override/i }).click();
    await configurationPage.applyButton().click();
    await expect(configurationPage.applyConfirmationButton()).toBeVisible();
    await configurationPage.applyConfirmationButton().click();
    await expect(configurationPage.applyButton()).toBeDisabled();
    await configurationPage.sectionLink("Agent-owned override").click();
    await expect(page.getByRole("heading", { name: "No override draft" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Create new draft" })).toBeVisible();
    await expect(page.getByText(filesAreSent)).toBeVisible();
  });

  test("edits an existing Override Draft loaded from the server", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    let draft = { ...mockAgentOverrideDraft, updated_at: "2026-05-14T09:14:00Z" };
    const configuration = {
      ...mockAgentConfiguration,
      draft,
      shared_versions: [mockAgentConfiguration.active],
    };

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(configuration) });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration/draft`, async (route) => {
      if (route.request().method() !== "PATCH") {
        await route.fallback();
        return;
      }
      const body = route.request().postDataJSON() as Record<string, unknown>;
      draft = {
        ...draft,
        soul_md: (body.soul_md as string | undefined) ?? draft.soul_md,
        updated_at: "2026-05-14T09:16:00Z",
      };
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(draft) });
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Agent-owned override").click();

    await expect(page.getByRole("heading", { name: "Override draft" })).toBeVisible();
    await page.getByRole("button", { name: "Edit", exact: true }).click();

    await expect(configurationPage.draftHeading()).toBeVisible();
    const soulField = configurationPage.artifact("SOUL.md").last();
    await soulField.fill("# Edited existing draft");
    await expect(soulField).toHaveValue("# Edited existing draft");
    await expect(configurationPage.saveDraftButton()).toBeEnabled();

    await configurationPage.saveDraftButton().click();
    await expect(page.getByRole("heading", { name: "Override draft" })).toBeVisible();
    await expect(configurationPage.saveDraftButton()).toHaveCount(0);
  });

  const suggestion = "If nothing changed, reply NO_REPLY.";
  const draftConflicts = [
    { ...mockTemplateConflict, first_line: 1, last_line: 1, suggestion },
    { ...mockTemplateConflict, id: "conflict-soul", file: "SOUL.md", quote: "Be loud.", first_line: 1, last_line: 1 },
  ];

  test("shows an Agent draft's conflicts, fixes one, dismisses one and names the rest before publishing", async ({
    page,
  }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const draft = { ...mockAgentOverrideDraft, soul_md: "Be loud.", heartbeat_md: mockTemplateConflict.quote };
    const saved = { ...draft, heartbeat_md: suggestion, updated_at: "2026-05-14T09:16:00Z" };
    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await dataSupport.agents.interceptGetAgentConfigurationRequest({ body: { ...mockAgentConfiguration, draft } });
    await dataSupport.agents.interceptUpdateAgentOverrideDraftRequest({ body: saved });
    const [heartbeat, soul] = draftConflicts;
    let conflicts = [heartbeat, soul];
    await dataSupport.agents.interceptAgentDraftCheck(() => ({ ...mockTemplateCheck, conflicts }));

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Agent-owned override").click();
    const check = page.getByRole("region", { name: "Conflict check" });
    await expect(check.getByText("2 lines conflict with platform rules")).toBeVisible();
    await expect(check.getByRole("button", { name: "Use this" })).toHaveCount(0);
    await check.getByRole("button", { name: "HEARTBEAT.md, line 1" }).click();
    await expect(configurationPage.artifact("HEARTBEAT.md").last()).toBeFocused();

    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await check.getByRole("button", { name: "Use this" }).click();
    await expect(configurationPage.artifact("HEARTBEAT.md").last()).toHaveValue(suggestion);
    await expect(check.getByText("From your last save. Save to check again.")).toBeVisible();
    conflicts = [soul];
    await configurationPage.saveDraftButton().click();

    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();
    await page.getByRole("button", { name: "Publish", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Publish this override?" });
    await expect(dialog.getByText("SOUL.md, line 1", { exact: true })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Publish override" })).toBeEnabled();
    await dialog.getByRole("button", { name: "Cancel" }).click();

    const dismissal = page.waitForRequest((request) => request.url().endsWith("/draft/check/dismissals/conflict-soul"));
    conflicts = [{ ...soul, dismissed: true }];
    await check.getByRole("button", { name: "Dismiss" }).click();
    expect((await dismissal).method()).toBe("POST");
    await expect(check.getByText("No open conflicts", { exact: true })).toBeVisible();
  });

  test("does not offer a suggestion for the wrong one of two identical lines in an Agent draft", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const quote = mockTemplateConflict.quote;
    const weekly = `# Weekly\n${quote}`;
    const draft = { ...mockAgentOverrideDraft, agents_md: `# Daily\n${quote}\n\n${weekly}` };
    const line = { ...mockTemplateConflict, file: "AGENTS.md" };
    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await dataSupport.agents.interceptGetAgentConfigurationRequest({ body: { ...mockAgentConfiguration, draft } });
    await dataSupport.agents.interceptAgentDraftCheck(() => ({
      ...mockTemplateCheck,
      conflicts: [
        { ...line, first_line: 2, last_line: 2, suggestion: "Daily wording." },
        { ...line, first_line: 5, last_line: 5, suggestion: "Weekly wording." },
      ],
    }));

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Agent-owned override").click();
    const check = page.getByRole("region", { name: "Conflict check" });
    await expect(check.getByText("2 lines conflict with platform rules")).toBeVisible();
    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await expect(check.getByRole("button", { name: "Use this" })).toHaveCount(2);
    await check.getByRole("button", { name: "AGENTS.md, line 2" }).click();
    await configurationPage.artifact("AGENTS.md").last().fill(weekly);

    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();
    await expect(check.getByRole("button", { name: "Use this" })).toHaveCount(0);
  });

  test("jumps to the clicked line of a long Agent draft, while viewing and editing", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const lines = Array.from(
      { length: 300 },
      (_, index) =>
        `Team ${String(index + 1).padStart(3, "0")} sends its weekly numbers to the shared sheet, and the totals are added up in euros before the report is written and posted for everyone to read.`,
    );
    const places = [20, 290, 150];
    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await dataSupport.agents.interceptGetAgentConfigurationRequest({
      body: { ...mockAgentConfiguration, draft: { ...mockAgentOverrideDraft, heartbeat_md: lines.join("\n") } },
    });
    await dataSupport.agents.interceptAgentDraftCheck(() => ({
      ...mockTemplateCheck,
      conflicts: places.map((line) => ({
        ...mockTemplateConflict,
        id: `conflict-${line}`,
        quote: lines[line - 1],
        first_line: line,
        last_line: line,
      })),
    }));

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Agent-owned override").click();
    const check = page.getByRole("region", { name: "Conflict check" });
    const box = configurationPage.artifact("HEARTBEAT.md").last();
    for (const [mode, width] of [
      ["viewing", 1920],
      ["viewing", 800],
      ["editing", 800],
      ["editing", 1920],
    ] as const) {
      await page.setViewportSize({ width, height: 900 });
      const edit = page.getByRole("button", { name: "Edit", exact: true });
      if (mode === "editing" && (await edit.isVisible())) await edit.click();
      for (const line of places) {
        await check.getByRole("button", { name: `HEARTBEAT.md, line ${line}`, exact: true }).click();
        const shown = await box.evaluate((element: HTMLTextAreaElement, index) => {
          const { paddingTop, paddingBottom } = getComputedStyle(element);
          const padding = parseFloat(paddingTop) + parseFloat(paddingBottom);
          const height = (element.scrollHeight - padding) / element.value.split("\n").length;
          const top = element.getBoundingClientRect().top - element.scrollTop + parseFloat(paddingTop);
          return {
            selected: element.value.slice(element.selectionStart, element.selectionEnd),
            fromMiddle: Math.abs(top + (index + 0.5) * height - window.innerHeight / 2),
          };
        }, line - 1);
        expect(shown.selected, mode).toBe(lines[line - 1]);
        expect(shown.fromMiddle, `line ${line} while ${mode} at ${width}`).toBeLessThan(100);
      }
    }
  });

  test("does not ask for an Agent draft's check for someone who may not edit the Agent", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, allowed_actions: ["agent.read"] } });
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await dataSupport.agents.interceptGetAgentConfigurationRequest({
      body: { ...mockAgentConfiguration, draft: mockAgentOverrideDraft },
    });
    let asked = false;
    await dataSupport.agents.interceptAgentDraftCheck(() => {
      asked = true;
      return mockTemplateCheck;
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Agent-owned override").click();
    await expect(page.getByRole("heading", { name: "Override draft" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Conflict check" })).toHaveCount(0);
    expect(asked).toBe(false);
  });

  test("repins to a labeled Platform source update without changing the local Override Draft", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const sourceUpdate = {
      ...mockAgentConfiguration.active,
      id: "66666666-6666-4666-8666-666666666662",
      version: 2,
      template_name: "General Purpose",
      description: "Platform source v2",
      soul_md: "# Platform source v2",
      source_type: "platform",
      source_template_key: "general-purpose",
      source_template_version: 2,
      source_platform_template_id: "55555555-5555-4555-8555-555555555551",
      source_agent_template_id: null,
      state: "published",
      pin_type: "shared",
    };
    const localDraft = {
      ...mockAgentOverrideDraft,
      soul_md: "# Local draft change",
    };
    let configuration: Record<string, unknown> = {
      ...mockAgentConfiguration,
      active: { ...mockAgentOverrideVersion, state: "active" },
      draft: localDraft,
      override_versions: [mockAgentOverrideVersion],
      source_update: sourceUpdate,
    };
    let currentAgent: Record<string, unknown> = {
      ...mockAgent,
      status: "STOPPED",
      template_pin_type: "override",
      override_version: 1,
    };

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await dataSupport.agents.interceptGetTemplatesRequest();
    await dataSupport.agents.interceptGetTemplateVersionsRequest();
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentAgent) });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(configuration) });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration/select`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      currentAgent = { ...currentAgent, template_pin_type: "shared", override_version: null };
      configuration = {
        ...configuration,
        active: { ...sourceUpdate, state: "active" },
        source_update: null,
      };
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentAgent) });
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Template selection").click();
    await expect(page.getByText(/newer Platform source version \(v2\)/)).toBeVisible();
    await configurationPage.versionSelect().click();
    await expect(page.getByText("Platform update").first()).toBeVisible();
    await page.getByRole("option", { name: /v2.*Platform update/i }).click();
    await configurationPage.applyButton().click();
    await configurationPage.applyConfirmationButton().click();
    await expect(configurationPage.applyButton()).toBeDisabled();

    await configurationPage.sectionLink("Agent-owned override").click();
    await expect(configurationPage.draftHeading()).toBeVisible();
    await expect(configurationPage.artifact("SOUL.md").last()).toHaveValue("# Local draft change");
  });

  test("restarts a running Agent even when a source-update selection fails", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const sourceUpdate = {
      ...mockAgentConfiguration.active,
      id: "66666666-6666-4666-8666-666666666662",
      version: 2,
      template_name: "Maya Organization",
      source_template_version: 2,
      state: "published",
      pin_type: "shared",
    };
    const configuration = {
      ...mockAgentConfiguration,
      active: { ...mockAgentOverrideVersion, state: "active" },
      source_update: sourceUpdate,
      override_versions: [mockAgentOverrideVersion],
    };

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await dataSupport.agents.interceptGetTemplatesRequest();
    await dataSupport.agents.interceptGetTemplateVersionsRequest();
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "RUNNING", template_pin_type: "override", override_version: 1 },
    });
    await dataSupport.agents.interceptStopAgentRequest();
    await dataSupport.agents.interceptStartAgentRequest();
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(configuration) });
    });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration/select`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 409,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Selection conflict" }),
      });
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Template selection").click();
    await configurationPage.versionSelect().click();
    await page.getByRole("option", { name: /v2.*Organization update/i }).click();
    await configurationPage.applyButton().click();
    const stopPromise = page.waitForRequest(
      (request) => request.url().endsWith(`/agents/${MOCK_AGENT_ID}/stop`) && request.method() === "POST",
    );
    const startPromise = page.waitForRequest(
      (request) => request.url().endsWith(`/agents/${MOCK_AGENT_ID}/start`) && request.method() === "POST",
    );
    await configurationPage.applyConfirmationButton().click();
    await Promise.all([stopPromise, startPromise]);
  });

  test("keeps override creation available and restarts running Agents when applying changes", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "RUNNING" },
    });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.agents.interceptGetModelsRequest();
    await dataSupport.agents.interceptUpdateAgentRequest();
    await dataSupport.agents.interceptStopAgentRequest();
    await dataSupport.agents.interceptStartAgentRequest();

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Agent-owned override").click();
    await expect(page.getByRole("button", { name: "Create override", exact: true })).toBeVisible();
    await expect(page.getByText(filesAreSent)).toBeVisible();

    await configurationPage.sectionLink("Profile").click();
    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await page.getByLabel("Agent name").fill("Maya running");

    const stopPromise = page.waitForRequest(
      (request) => request.url().endsWith(`/agents/${MOCK_AGENT_ID}/stop`) && request.method() === "POST",
    );
    const updatePromise = page.waitForRequest(
      (request) => request.url().endsWith(`/agents/${MOCK_AGENT_ID}`) && request.method() === "PATCH",
    );
    const startPromise = page.waitForRequest(
      (request) => request.url().endsWith(`/agents/${MOCK_AGENT_ID}/start`) && request.method() === "POST",
    );

    const footer = page.locator('section[aria-label="Profile"] footer');
    await expect(footer.getByRole("button", { name: "Apply & Restart", exact: true })).toBeEnabled();
    await footer.getByRole("button", { name: "Apply & Restart", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply & Restart", exact: true }).click();

    await Promise.all([stopPromise, updatePromise, startPromise]);
  });

  test("keeps the Skills editor visible and enables Apply for a pending addition", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [] },
    });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Skills").click();

    const section = page.locator('section[aria-label="Skills"]');
    await expect(section.getByPlaceholder("Search skills…")).toBeVisible();
    await expect(section.getByRole("button", { name: "Edit", exact: true })).toHaveCount(0);

    const applyButton = section.getByRole("button", { name: "Apply", exact: true });
    await expect(applyButton).toBeDisabled();

    // my-tool is the second fixture row and has no credential requirements.
    await section.getByRole("button", { name: "Add", exact: true }).nth(1).click();
    await expect(section.getByText("my-tool", { exact: true }).last()).toBeVisible();
    await expect(applyButton).toBeEnabled();
  });

  test("enables Apply when an assigned skill is marked for removal", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const assignedSkill = {
      id: MOCK_CUSTOM_SKILL_ID,
      name: "my-tool",
      source: "custom",
      requiredProviders: [],
      toolsPointer: null,
      required: false,
      createdAt: "2026-01-01T00:00:00Z",
      updatedAt: "2026-01-01T00:00:00Z",
      version: 1,
    };

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [assignedSkill] },
    });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Skills").click();

    const section = page.locator('section[aria-label="Skills"]');
    const applyButton = section.getByRole("button", { name: "Apply", exact: true });
    await expect(applyButton).toBeDisabled();
    await section.getByRole("button", { name: "Remove", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove skill", exact: true }).click();
    await expect(section.getByRole("button", { name: "Undo", exact: true })).toBeVisible();
    await expect(applyButton).toBeEnabled();
  });

  test("loads more available skills as the user reaches the end of the list", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const firstPage = Array.from({ length: 15 }, (_, index) => ({
      ...mockCustomSkill,
      id: `66666666-6666-4666-8666-${String(index).padStart(12, "0")}`,
      name: `paged-skill-${index}`,
      slug: `paged-skill-${index}`,
    }));
    const secondPage = {
      ...mockCustomSkill,
      id: "66666666-6666-4666-8666-000000000015",
      name: "paged-skill-15",
      slug: "paged-skill-15",
    };

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [] },
    });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest({
      pages: [firstPage, [secondPage]],
      total: 16,
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Skills").click();
    await expect(page.getByText("paged-skill-0", { exact: true })).toBeVisible();

    await scrollPage(page, "bottom");
    await expect(page.getByText("paged-skill-15", { exact: true })).toBeVisible();
  });

  test("debounces Skills search and sends the query to the API", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const skillRequests: string[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (request.method() === "GET" && url.pathname.endsWith(`/agents/${MOCK_AGENT_ID}/skills`)) {
        skillRequests.push(url.toString());
      }
    });

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills: [] },
    });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Skills").click();
    const search = page.getByPlaceholder("Search skills…");
    await expect(search).toBeVisible();
    await expect.poll(() => skillRequests.length).toBe(1);

    await search.fill("jira");
    await expect.poll(() => skillRequests.length, { timeout: 200 }).toBe(1);
    await expect.poll(() => skillRequests.length, { timeout: 2_000 }).toBe(2);
    expect(new URL(skillRequests[1]).searchParams.get("search")).toBe("jira");
  });

  test("re-pins an assigned skill to a specific version and sends skill_versions", async ({ page }) => {
    const dataSupport = new DataSupport(page);
    const configurationPage = new AgentConfigurationPage(page);
    const assignedSkill = {
      id: MOCK_CUSTOM_SKILL_ID,
      name: "my-tool",
      source: "custom",
      requiredProviders: [],
      toolsPointer: null,
      required: false,
      createdAt: "2026-01-01T00:00:00Z",
      updatedAt: "2026-01-01T00:00:00Z",
      version: 1,
    };
    let currentAgent = { ...mockAgent, status: "STOPPED", skills: [assignedSkill] };

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({ body: currentAgent });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.skills.interceptGetSkillsRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await page.route(
      `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/skills/${MOCK_CUSTOM_SKILL_ID}/versions`,
      async (route) => {
        if (route.request().method() !== "GET") {
          await route.fallback();
          return;
        }
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify([
            { version: 2, created_by: null, created_at: "2026-01-02T00:00:00Z", is_pinned_by_agent: false },
            { version: 1, created_by: null, created_at: "2026-01-01T00:00:00Z", is_pinned_by_agent: false },
          ]),
        });
      },
    );
    let sentBody: Record<string, unknown> | undefined;
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, async (route) => {
      if (route.request().method() !== "PATCH") {
        await route.fallback();
        return;
      }
      sentBody = route.request().postDataJSON() as Record<string, unknown>;
      currentAgent = { ...currentAgent, skills: [{ ...assignedSkill, version: 2 }] };
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(currentAgent) });
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Skills").click();
    await expect(page.getByRole("combobox", { name: "Version for my-tool" })).toHaveText("Version v1");
    await expect(page.getByRole("button", { name: "Edit", exact: true })).toHaveCount(0);

    await page.getByRole("combobox", { name: "Version for my-tool" }).click();
    await page.getByRole("option", { name: "Version v2", exact: true }).click();

    const footer = page.locator('section[aria-label="Skills"] footer');
    await expect(footer.getByRole("button", { name: "Apply", exact: true })).toBeEnabled();
    await footer.getByRole("button", { name: "Apply", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();

    expect(sentBody?.skill_versions).toEqual([{ skill_id: MOCK_CUSTOM_SKILL_ID, version: 2 }]);
    await expect(page.getByRole("combobox", { name: "Version for my-tool" })).toHaveText("Version v2");
  });

  const requiredSkill = ({
    id,
    name,
    version,
    groupKey = null,
  }: {
    id: string;
    name: string;
    version: number;
    groupKey?: string | null;
  }) => ({
    id,
    name,
    source: "custom",
    required_providers: [],
    tools_pointer: null,
    version,
    group_key: groupKey,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  });

  const agentSkill = ({ id, name, version }: { id: string; name: string; version: number }) => ({
    id,
    name,
    source: "custom",
    required_providers: [],
    tools_pointer: null,
    required: true,
    version,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  });

  const templateVersionsWith = (v1: unknown[], v2: unknown[]) => [
    {
      ...mockAgentTemplate,
      id: "66666666-6666-4666-8666-666666666602",
      version: 2,
      required_skills: v2,
    },
    {
      ...mockAgentTemplate,
      id: "66666666-6666-4666-8666-666666666601",
      version: 1,
      required_skills: v1,
    },
  ];

  async function setUpTemplateSelection(page: Page, { skills, versions }: { skills: unknown[]; versions: unknown[] }) {
    const dataSupport = new DataSupport(page);
    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.agents.interceptGetAgentRequest({
      body: { ...mockAgent, status: "STOPPED", skills },
    });
    await dataSupport.agents.interceptGetAgentConfigurationRequest();
    await dataSupport.skills.interceptGetAgentSkillsRequest();
    await dataSupport.agents.interceptGetTemplatesRequest({
      body: { page: 1, page_size: 50, total: 1, items: [mockAgentTemplate] },
    });
    await dataSupport.agents.interceptGetTemplateVersionsRequest({ body: versions });
    await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration/select`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ...mockAgent, status: "STOPPED", skills }),
      });
    });
  }

  test("carries the required skill pin when the selected template version bumps it", async ({ page }) => {
    const configurationPage = new AgentConfigurationPage(page);
    const skill = { id: MOCK_CUSTOM_SKILL_ID, name: "my-tool" };

    await setUpTemplateSelection(page, {
      skills: [agentSkill({ ...skill, version: 1 })],
      versions: templateVersionsWith(
        [requiredSkill({ ...skill, version: 1 })],
        [requiredSkill({ ...skill, version: 2 })],
      ),
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Template selection").click();
    await configurationPage.versionSelect().click();
    await page.getByRole("option", { name: /v2/ }).click();
    await configurationPage.applyButton().click();

    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("also update the skills");
    await expect(dialog).toContainText("my-tool");
    await expect(dialog).toContainText("v1 → v2");

    const selectRequest = page.waitForRequest(
      (request) => request.url().includes("/configuration/select") && request.method() === "POST",
    );
    await configurationPage.applyConfirmationButton().click();
    const body = (await selectRequest).postDataJSON() as Record<string, unknown>;

    expect(body.template_version).toEqual(2);
    expect(body.skill_versions).toEqual([{ skill_id: MOCK_CUSTOM_SKILL_ID, version: 2 }]);
  });

  test("leaves a satisfied requirement group untouched", async ({ page }) => {
    const configurationPage = new AgentConfigurationPage(page);
    const chosen = { id: MOCK_CUSTOM_SKILL_ID, name: "my-tool" };
    const alternative = { id: MOCK_JIRA_SKILL_ID, name: "jira" };
    const group = [
      requiredSkill({ ...chosen, version: 1, groupKey: "vcs" }),
      requiredSkill({ ...alternative, version: 1, groupKey: "vcs" }),
    ];

    await setUpTemplateSelection(page, {
      skills: [agentSkill({ ...chosen, version: 1 }), agentSkill({ ...alternative, version: 2 })],
      versions: templateVersionsWith(group, group),
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Template selection").click();
    await configurationPage.versionSelect().click();
    await page.getByRole("option", { name: /v2/ }).click();
    await configurationPage.applyButton().click();

    await expect(page.getByRole("dialog")).not.toContainText("also update the skills");

    const selectRequest = page.waitForRequest(
      (request) => request.url().includes("/configuration/select") && request.method() === "POST",
    );
    await configurationPage.applyConfirmationButton().click();
    const body = (await selectRequest).postDataJSON() as Record<string, unknown>;

    expect(body.skill_versions).toBeUndefined();
  });

  test("adds a newly required standalone skill in the same request", async ({ page }) => {
    const configurationPage = new AgentConfigurationPage(page);
    const held = { id: MOCK_CUSTOM_SKILL_ID, name: "my-tool" };
    const added = { id: MOCK_JIRA_SKILL_ID, name: "jira" };

    await setUpTemplateSelection(page, {
      skills: [agentSkill({ ...held, version: 1 })],
      versions: templateVersionsWith(
        [requiredSkill({ ...held, version: 1 })],
        [requiredSkill({ ...held, version: 1 }), requiredSkill({ ...added, version: 3 })],
      ),
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Template selection").click();
    await configurationPage.versionSelect().click();
    await page.getByRole("option", { name: /v2/ }).click();

    await expect(page.getByText("Applying adds jira v3 to this Agent.")).toBeVisible();
    await expect(configurationPage.applyButton()).toBeEnabled();
    await configurationPage.applyButton().click();
    await expect(page.getByRole("dialog")).toContainText("added at v3");

    const selectRequest = page.waitForRequest(
      (request) => request.url().includes("/configuration/select") && request.method() === "POST",
    );
    await configurationPage.applyConfirmationButton().click();
    const body = (await selectRequest).postDataJSON() as Record<string, unknown>;

    expect(body.skill_ids).toEqual([MOCK_JIRA_SKILL_ID]);
    expect(body.skill_versions).toEqual([{ skill_id: MOCK_JIRA_SKILL_ID, version: 3 }]);
  });

  test("blocks Apply until a requirement group member is chosen", async ({ page }) => {
    const configurationPage = new AgentConfigurationPage(page);
    const first = { id: MOCK_CUSTOM_SKILL_ID, name: "my-tool" };
    const second = { id: MOCK_JIRA_SKILL_ID, name: "jira" };
    const group = [
      requiredSkill({ ...first, version: 1, groupKey: "vcs" }),
      requiredSkill({ ...second, version: 2, groupKey: "vcs" }),
    ];

    await setUpTemplateSelection(page, {
      skills: [],
      versions: templateVersionsWith([], group),
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Template selection").click();
    await configurationPage.versionSelect().click();
    await page.getByRole("option", { name: /v2/ }).click();

    await expect(configurationPage.applyButton()).toBeDisabled();
    await page.getByRole("radio", { name: "jira v2" }).click();
    await expect(configurationPage.applyButton()).toBeEnabled();

    await configurationPage.applyButton().click();
    const selectRequest = page.waitForRequest(
      (request) => request.url().includes("/configuration/select") && request.method() === "POST",
    );
    await configurationPage.applyConfirmationButton().click();
    const body = (await selectRequest).postDataJSON() as Record<string, unknown>;

    expect(body.skill_ids).toEqual([MOCK_JIRA_SKILL_ID]);
    expect(body.skill_versions).toEqual([{ skill_id: MOCK_JIRA_SKILL_ID, version: 2 }]);
  });

  test("blocks Apply when a required skill needs an unconfigured credential", async ({ page }) => {
    const configurationPage = new AgentConfigurationPage(page);
    const held = { id: MOCK_CUSTOM_SKILL_ID, name: "my-tool" };
    const gated = {
      ...requiredSkill({ id: MOCK_JIRA_SKILL_ID, name: "jira", version: 3 }),
      required_providers: ["jira"],
    };

    await setUpTemplateSelection(page, {
      skills: [agentSkill({ ...held, version: 1 })],
      versions: templateVersionsWith(
        [requiredSkill({ ...held, version: 1 })],
        [requiredSkill({ ...held, version: 1 }), gated],
      ),
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Template selection").click();
    await configurationPage.versionSelect().click();
    await page.getByRole("option", { name: /v2/ }).click();

    await expect(page.getByText("need credentials that are not configured")).toContainText("jira");
    await expect(configurationPage.applyButton()).toBeDisabled();
  });

  test("blocks Apply when a version move needs an unconfigured credential", async ({ page }) => {
    const configurationPage = new AgentConfigurationPage(page);
    const bumped = { id: MOCK_CUSTOM_SKILL_ID, name: "my-tool" };

    await setUpTemplateSelection(page, {
      skills: [agentSkill({ ...bumped, version: 1 })],
      versions: templateVersionsWith(
        [requiredSkill({ ...bumped, version: 1 })],
        [
          {
            ...requiredSkill({ ...bumped, version: 2 }),
            required_providers: ["jira"],
          },
        ],
      ),
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Template selection").click();
    await configurationPage.versionSelect().click();
    await page.getByRole("option", { name: /v2/ }).click();

    await expect(page.getByText("need credentials that are not configured")).toContainText("jira");
    await expect(configurationPage.applyButton()).toBeDisabled();
  });

  test("keeps a template-required skill version locked in the Skills section", async ({ page }) => {
    const configurationPage = new AgentConfigurationPage(page);
    const skill = { id: MOCK_CUSTOM_SKILL_ID, name: "my-tool" };

    await setUpTemplateSelection(page, {
      skills: [agentSkill({ ...skill, version: 1 })],
      versions: templateVersionsWith(
        [requiredSkill({ ...skill, version: 1 })],
        [requiredSkill({ ...skill, version: 2 })],
      ),
    });

    await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
    await configurationPage.sectionLink("Skills").click();

    const versionSelect = page.getByRole("combobox", { name: "Version for my-tool" });
    await expect(versionSelect).toBeDisabled();
    await expect(versionSelect).toHaveAttribute("title", /Change it in the Template section/);
  });

  test.describe("Gmail sign-in is not offered while the Google app is unverified", () => {
    async function openConfiguration(page: Page, agent: Record<string, unknown>) {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED", ...agent } });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      await dataSupport.skills.interceptGetAgentSkillsRequest({ body: [mockGmailSkill, mockCustomSkill] });
      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      return configurationPage;
    }

    test("offers Gmail with an app password but not Gmail sign-in", async ({ page }) => {
      const configurationPage = await openConfiguration(page, {});
      await configurationPage.sectionLink("Integrations").click();
      const section = page.locator('section[aria-label="Integrations"]');
      await section.getByRole("button", { name: "Edit", exact: true }).click();

      await expect(section.getByRole("button", { name: "Gmail (app password)", exact: true })).toBeVisible();
      await expect(section.getByRole("button", { name: "Gmail", exact: true })).toHaveCount(0);
      await expect(section.getByRole("button", { name: "Google Workspace", exact: true })).toBeVisible();
    });

    test("does not offer the skill that needs Gmail sign-in", async ({ page }) => {
      const configurationPage = await openConfiguration(page, { skills: [] });
      await configurationPage.sectionLink("Skills").click();
      const section = page.locator('section[aria-label="Skills"]');

      await expect(section.getByText(mockCustomSkill.name, { exact: true })).toBeVisible();
      await expect(section.getByText(mockGmailSkill.name, { exact: true })).toHaveCount(0);
    });

    test("still shows a Gmail sign-in an Agent already has", async ({ page }) => {
      const configurationPage = await openConfiguration(page, {
        secrets: [{ provider: "gmail", secret_name: "Gmail credential", source: "agent_secret" }],
      });
      await configurationPage.sectionLink("Integrations").click();
      const section = page.locator('section[aria-label="Integrations"]');
      await section.getByRole("button", { name: "Edit", exact: true }).click();

      await expect(section.locator("summary").filter({ hasText: "Gmail" })).toBeVisible();
    });
  });

  // The one-click Gmail flow below is kept for when the Google app is verified; it is not
  // offered until then (see `offered` on the gmail provider in src/features/agents/integrations.ts).
  // Re-enable these tests when that flag is removed.
  test.describe.skip("Gmail", () => {
    // Stands in for Google: the authorize URL points the popup straight at our callback,
    // which hands the code back to the page. Records what the page sent at each step.
    async function mockGoogleSignIn(page: Page) {
      const sent: {
        authorizeQuery?: URLSearchParams;
        tokenBody?: Record<string, unknown>;
        patchBody?: Record<string, unknown>;
      } = {};
      await page.route("**/api/v1/integrations/google/authorize-url*", async (route) => {
        const url = new URL(route.request().url());
        sent.authorizeQuery = url.searchParams;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            authorize_url: `${url.origin}/api/v1/integrations/google/callback?code=the-code&state=the-state`,
          }),
        });
      });
      await page.context().route("**/api/v1/integrations/google/callback*", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "text/html",
          body: `<script>window.opener.postMessage({type: "google-oauth", provider: "gmail", code: "the-code"}, window.location.origin); window.close();</script>`,
        });
      });
      await page.route("**/api/v1/integrations/google/token", async (route) => {
        sent.tokenBody = route.request().postDataJSON() as Record<string, unknown>;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            refresh_token: "the-refresh-token",
            email: "someone@example.com",
            granted_scopes: ["openid", "https://www.googleapis.com/auth/gmail.readonly"],
          }),
        });
      });
      await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, async (route) => {
        if (route.request().method() !== "PATCH") {
          await route.fallback();
          return;
        }
        sent.patchBody = route.request().postDataJSON() as Record<string, unknown>;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            ...mockAgent,
            status: "STOPPED",
            secrets: [{ provider: "gmail", secret_name: "Gmail credential", shared_credential_id: null }],
          }),
        });
      });
      return sent;
    }

    async function openIntegrationsAndAddGmail(page: Page) {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      const sent = await mockGoogleSignIn(page);

      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      await configurationPage.sectionLink("Integrations").click();
      const section = page.locator('section[aria-label="Integrations"]');
      await section.getByRole("button", { name: "Edit", exact: true }).click();
      await section.getByRole("button", { name: "Gmail", exact: true }).click();
      return { section, sent };
    }

    async function apply(page: Page, section: import("@playwright/test").Locator) {
      await section.getByRole("button", { name: "Apply", exact: true }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();
    }

    test("connects in one click on the shared Google client", async ({ page }) => {
      const { section, sent } = await openIntegrationsAndAddGmail(page);

      // Nothing to fill in: no service or access-level choice, and no client fields.
      await expect(section.getByRole("checkbox")).toHaveCount(0);
      await expect(section.getByPlaceholder(/apps\.googleusercontent\.com/)).toHaveCount(0);
      await section.getByRole("button", { name: "Authenticate with Google" }).click();

      await expect(section.getByText("Connected as someone@example.com")).toBeVisible();
      expect(sent.authorizeQuery?.get("provider")).toBe("gmail");
      expect(sent.authorizeQuery?.has("client_id")).toBe(false);
      expect(sent.authorizeQuery?.has("services")).toBe(false);
      expect(sent.tokenBody).toEqual({ code: "the-code" });

      await apply(page, section);
      await expect.poll(() => sent.patchBody).toBeDefined();
      expect(sent.patchBody?.secrets).toEqual([
        {
          provider: "gmail",
          content: {
            refresh_token: "the-refresh-token",
            client_id: "",
            client_secret: "",
            email: "someone@example.com",
            scopes: ["openid", "https://www.googleapis.com/auth/gmail.readonly"],
          },
        },
      ]);
    });

    test("connects in one click when the Gmail skill is added", async ({ page }) => {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED", skills: [] } });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      await dataSupport.skills.interceptGetAgentSkillsRequest({ body: [mockGmailSkill] });
      const sent = await mockGoogleSignIn(page);

      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      await configurationPage.sectionLink("Skills").click();
      const section = page.locator('section[aria-label="Skills"]');
      await section.getByRole("button", { name: "Add", exact: true }).click();
      await section.getByRole("button", { name: "Authenticate with Google" }).click();

      await expect(section.getByText("Connected as someone@example.com")).toBeVisible();
      expect(sent.authorizeQuery?.get("provider")).toBe("gmail");
      expect(sent.authorizeQuery?.has("client_id")).toBe(false);
    });

    test("lets you sign in with your own Google client instead", async ({ page }) => {
      const { section, sent } = await openIntegrationsAndAddGmail(page);

      await section.getByRole("button", { name: /Use your own Google client/ }).click();
      await section.getByPlaceholder(/apps\.googleusercontent\.com/).fill("own.apps.googleusercontent.com");
      await section.getByPlaceholder(/GOCSPX/).fill("own-secret");
      await section.getByRole("button", { name: "Authenticate with Google" }).click();

      await expect(section.getByText("Connected as someone@example.com")).toBeVisible();
      expect(sent.authorizeQuery?.get("client_id")).toBe("own.apps.googleusercontent.com");
      expect(sent.tokenBody).toEqual({
        code: "the-code",
        client_id: "own.apps.googleusercontent.com",
        client_secret: "own-secret",
      });

      await apply(page, section);
      await expect.poll(() => sent.patchBody).toBeDefined();
      const [saved] = sent.patchBody?.secrets as { content: Record<string, unknown> }[];
      expect(saved.content.client_id).toBe("own.apps.googleusercontent.com");
      expect(saved.content.client_secret).toBe("own-secret");
    });

    test("refuses a client ID that isn't a Google client ID", async ({ page }) => {
      const { section, sent } = await openIntegrationsAndAddGmail(page);

      await section.getByRole("button", { name: /Use your own Google client/ }).click();
      // What a browser autofills from a saved login: the email in the ID field, the password in the secret.
      await section.getByPlaceholder(/apps\.googleusercontent\.com/).fill("someone@example.com");
      await section.getByPlaceholder(/GOCSPX/).fill("a-saved-password");
      await section.getByRole("button", { name: "Authenticate with Google" }).click();

      await expect(section.getByText(/client ID ends in \.apps\.googleusercontent\.com/)).toBeVisible();
      expect(sent.authorizeQuery).toBeUndefined();
    });

    test("keeps saved logins out of the client fields", async ({ page }) => {
      const { section } = await openIntegrationsAndAddGmail(page);

      await section.getByRole("button", { name: /Use your own Google client/ }).click();
      const clientId = section.getByPlaceholder(/apps\.googleusercontent\.com/);
      const clientSecret = section.getByPlaceholder(/GOCSPX/);
      // Browsers skip autocomplete="off" on a password field, but never fill a saved
      // password into a "new-password" one; the data- attributes opt out of password managers.
      await expect(clientSecret).toHaveAttribute("autocomplete", "new-password");
      for (const field of [clientId, clientSecret]) {
        await expect(field).toHaveAttribute("data-1p-ignore", "true");
        await expect(field).toHaveAttribute("data-lpignore", "true");
        await expect(field).toHaveAttribute("data-form-type", "other");
      }
    });
  });

  test.describe("Gmail (app password)", () => {
    const savedIsolation = {
      desired: true,
      applied: null,
      last_verified: null,
      reconnect_required: false,
      generation: null,
      pending: true,
      switch_available: false,
      supported_modes: ["isolated"],
      direct_description: "An app password cannot be limited to reading, so it is never given to this Agent.",
      isolated_description: "The app password stays outside this Agent; Agent Barn reads the inbox for it, read-only.",
    };

    async function openIntegrations(page: Page, secrets: unknown[]) {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED", secrets } });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      const sent: { patchBody?: Record<string, unknown>; isolation: unknown[] } = { isolation: [] };
      await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, async (route) => {
        if (route.request().method() !== "PATCH") return route.fallback();
        sent.patchBody = route.request().postDataJSON() as Record<string, unknown>;
        await route.fulfill({
          json: {
            ...mockAgent,
            status: "STOPPED",
            secrets: [
              {
                provider: "gmail_app_password",
                secret_name: "Gmail app password",
                source: "agent_secret",
                isolation: savedIsolation,
              },
            ],
          },
        });
      });
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/gmail_app_password/isolation`,
        async (route) => {
          sent.isolation.push(route.request().postDataJSON());
          await route.fulfill({ json: { ...mockAgent, status: "STOPPED" } });
        },
      );
      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      await configurationPage.sectionLink("Integrations").click();
      const section = page.locator('section[aria-label="Integrations"]');
      await section.getByRole("button", { name: "Edit", exact: true }).click();
      return { section, sent };
    }

    test("connects with an address and app password, always isolated", async ({ page }) => {
      const { section, sent } = await openIntegrations(page, []);
      await section.getByRole("button", { name: "Gmail (app password)", exact: true }).click();

      await expect(section.getByText("myaccount.google.com/apppasswords", { exact: false })).toBeVisible();
      const isolation = section.getByRole("switch", { name: "Gmail (app password) isolation" });
      await expect(isolation).toBeChecked();
      await expect(isolation).toBeDisabled();
      await expect(section.getByText("The app password stays outside this Agent", { exact: false })).toBeVisible();

      await section.getByPlaceholder("you@gmail.com").fill("someone@gmail.com");
      await section.getByPlaceholder("abcd efgh ijkl mnop").fill("abcd efgh ijkl mnop");
      await section.getByRole("button", { name: "Apply", exact: true }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();

      await expect.poll(() => sent.patchBody).toBeDefined();
      expect(sent.patchBody?.secrets).toEqual([
        {
          provider: "gmail_app_password",
          content: { email: "someone@gmail.com", app_password: "abcd efgh ijkl mnop" },
        },
      ]);
      expect(sent.patchBody?.policies).toEqual([{ provider: "gmail_app_password", isolated: true }]);
      expect(sent.isolation).toEqual([]);
    });

    test("a saved app password stays isolated with nothing to apply", async ({ page }) => {
      const { section, sent } = await openIntegrations(page, [
        {
          provider: "gmail_app_password",
          secret_name: "Gmail app password",
          source: "agent_secret",
          isolation: savedIsolation,
        },
      ]);
      await page.locator("summary").filter({ hasText: "Gmail (app password)" }).click();

      const isolation = section.getByRole("switch", { name: "Gmail app password isolation" });
      await expect(isolation).toBeChecked();
      await expect(isolation).toBeDisabled();
      await expect(section.getByRole("button", { name: "Apply", exact: true })).toBeDisabled();
      expect(sent.isolation).toEqual([]);
    });
  });

  test.describe("SharePoint", () => {
    const APP_ID = "5ff671c1-57c7-44ef-a7b5-8fe4f81227f9";
    const TENANT_ID = "b6f28f4f-97fe-41e6-903a-ff6cc7633ae3";
    const REDIRECT_URI = "http://127.0.0.1:3003/api/v1/integrations/microsoft/callback";
    const ENTRA_APP = `https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationMenuBlade/~`;
    const teamsConnection = {
      ...mockCommunicationConnection,
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      agent_id: MOCK_AGENT_ID,
      platform_key: "teams",
      display_name: "Microsoft Teams",
    };
    const setup = {
      app_id: APP_ID,
      tenant_id: TENANT_ID,
      redirect_uri: REDIRECT_URI,
      admin_consent_url: `https://login.microsoftonline.com/${TENANT_ID}/v2.0/adminconsent?client_id=${APP_ID}&scope=rw`,
      read_only_admin_consent_url: `https://login.microsoftonline.com/${TENANT_ID}/v2.0/adminconsent?client_id=${APP_ID}&scope=ro`,
      app_permission_consent_url: `https://login.microsoftonline.com/${TENANT_ID}/v2.0/adminconsent?client_id=${APP_ID}&scope=app`,
    };
    const FINANCE = "https://contoso.sharepoint.com/sites/finance";
    const LEGAL = "https://contoso.sharepoint.com/sites/legal";

    async function mockTeamsAndSetup(
      page: import("@playwright/test").Page,
      connections: unknown[],
      access: Record<string, unknown> | null = null,
    ) {
      await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/connections`, async (route) => {
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(connections) });
      });
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint/setup*`,
        async (route) => {
          await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(setup) });
        },
      );
      await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint`, async (route) => {
        await route.fulfill(
          access
            ? { status: 200, contentType: "application/json", body: JSON.stringify(access) }
            : {
                status: 404,
                contentType: "application/json",
                body: JSON.stringify({ detail: "SharePoint isn't connected." }),
              },
        );
      });
    }

    async function openSkillsWithSharePoint(
      page: import("@playwright/test").Page,
      connections: unknown[],
      agentBodies: Record<string, unknown>[] = [{ ...mockAgent, status: "STOPPED", skills: [] }],
      access: Record<string, unknown> | null = null,
    ) {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      let agentRequests = 0;
      await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, async (route) => {
        if (route.request().method() !== "GET") {
          await route.fallback();
          return;
        }
        const body = agentBodies[Math.min(agentRequests, agentBodies.length - 1)];
        agentRequests += 1;
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
      });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      await dataSupport.skills.interceptGetAgentSkillsRequest({ body: [mockSharePointSkill] });
      await mockTeamsAndSetup(page, connections, access);

      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      await configurationPage.sectionLink("Skills").click();
      const section = page.locator('section[aria-label="Skills"]');
      await section.getByRole("button", { name: "Add", exact: true }).click();
      return section;
    }

    test("asks for a Microsoft Teams connection before SharePoint can be connected", async ({ page }) => {
      const section = await openSkillsWithSharePoint(page, []);

      await expect(section.getByText("Connect this agent to Microsoft Teams first")).toBeVisible();
      await expect(section.getByRole("link", { name: "Add a Microsoft Teams connection" })).toHaveAttribute(
        "href",
        new RegExp(`/agents/${MOCK_AGENT_ID}/configuration\\?section=channels`),
      );
      await expect(section.getByRole("button", { name: "Sign in with Microsoft" })).toHaveCount(0);
      await expect(section.getByRole("button", { name: "Apply", exact: true })).toBeDisabled();
    });

    test("walks through setting up the Teams app with direct links", async ({ page }) => {
      const section = await openSkillsWithSharePoint(page, [teamsConnection]);
      await section.getByLabel("Everything the person signing in can open").check();
      const guide = section.getByRole("list", { name: "Set up the Microsoft Teams app" });

      await expect(guide.getByRole("link", { name: "Open the app in Microsoft Entra" })).toHaveAttribute(
        "href",
        `${ENTRA_APP}/Overview/appId/${APP_ID}`,
      );
      await expect(guide.getByText(APP_ID)).toBeVisible();

      await expect(guide.getByText("Mobile and desktop applications", { exact: false }).first()).toBeVisible();
      await expect(guide.getByText(REDIRECT_URI)).toBeVisible();
      await expect(guide.getByRole("button", { name: "Copy redirect URI" })).toBeVisible();
      await expect(guide.getByRole("link", { name: "Open Authentication" }).first()).toHaveAttribute(
        "href",
        `${ENTRA_APP}/Authentication/appId/${APP_ID}`,
      );
      await expect(guide.getByText("Allow public client flows", { exact: false }).first()).toBeVisible();

      await expect(guide.getByRole("link", { name: "Open API permissions" }).first()).toHaveAttribute(
        "href",
        `${ENTRA_APP}/CallAnAPI/appId/${APP_ID}`,
      );
      await expect(guide.getByText("Sites.ReadWrite.All").first()).toBeVisible();
      await section.getByLabel("Read-only", { exact: true }).check();
      await expect(guide.getByText("Sites.Read.All").first()).toBeVisible();
      await expect(guide.getByText("Sites.ReadWrite.All")).toHaveCount(0);

      await expect(guide.getByRole("button", { name: "Copy approval link" })).toBeVisible();
      for (const link of await guide.getByRole("link", { name: "Microsoft's guide" }).all()) {
        await expect(link).toHaveAttribute("href", /^https:\/\/learn\.microsoft\.com\/en-us\/entra\//);
      }
      await expect(guide.getByRole("link", { name: "Microsoft's guide" })).toHaveCount(4);
    });

    test("lets an administrator approve from the panel", async ({ page }) => {
      const section = await openSkillsWithSharePoint(page, [teamsConnection]);
      // Stands in for Microsoft's admin consent page redirecting back to our callback.
      await page.context().route("https://login.microsoftonline.com/**", async (route) => {
        const callback = `${new URL(page.url()).origin}/api/v1/integrations/microsoft/callback?admin_consent=True`;
        await route.fulfill({
          status: 200,
          contentType: "text/html",
          body: `<script>location.replace(${JSON.stringify(callback)});</script>`,
        });
      });
      await page.context().route("**/api/v1/integrations/microsoft/callback*", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "text/html",
          body: `<script>window.opener.postMessage({type: "microsoft-oauth", adminConsent: true}, window.location.origin); window.close();</script>`,
        });
      });

      await section.getByRole("button", { name: "Approve as an administrator" }).click();

      await expect(section.getByText("Approved for your organization")).toBeVisible();
    });

    test("signs in through the agent's Teams app and saves only the skill", async ({ page }) => {
      const signedInAgent = {
        ...mockAgent,
        status: "STOPPED",
        skills: [],
        secrets: [{ provider: "sharepoint", secret_name: "SharePoint credential", shared_credential_id: null }],
      };
      const section = await openSkillsWithSharePoint(
        page,
        [teamsConnection],
        [{ ...mockAgent, status: "STOPPED", skills: [] }, signedInAgent],
      );

      let authorizeQuery: URLSearchParams | undefined;
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint/authorize-url*`,
        async (route) => {
          const url = new URL(route.request().url());
          authorizeQuery = url.searchParams;
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              authorize_url: `${url.origin}/api/v1/integrations/microsoft/callback?code=the-code&state=the-state`,
            }),
          });
        },
      );
      // Stands in for Microsoft redirecting the popup back to our callback page.
      await page.context().route("**/api/v1/integrations/microsoft/callback*", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "text/html",
          body: `<script>window.opener.postMessage({type: "microsoft-oauth", code: "the-code", state: "the-state"}, window.location.origin); window.close();</script>`,
        });
      });
      let signInBody: Record<string, unknown> | undefined;
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint/sign-in`,
        async (route) => {
          signInBody = route.request().postDataJSON() as Record<string, unknown>;
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({ email: "someone@contoso.com", read_only: true }),
          });
        },
      );
      let patchBody: Record<string, unknown> | undefined;
      await page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, async (route) => {
        if (route.request().method() !== "PATCH") {
          await route.fallback();
          return;
        }
        patchBody = route.request().postDataJSON() as Record<string, unknown>;
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(signedInAgent) });
      });

      await section.getByLabel("Everything the person signing in can open").check();
      await section.getByLabel("Read-only", { exact: true }).check();
      await expect(
        section.getByText("Signing in saves SharePoint access for this agent straight away", { exact: false }),
      ).toBeVisible();
      await expect(section.getByText("takes effect when the agent restarts", { exact: false })).toBeVisible();
      await section.getByRole("button", { name: "Sign in with Microsoft" }).click();

      await expect(section.getByText("Signed in as someone@contoso.com")).toBeVisible();
      expect(authorizeQuery?.get("connection_id")).toBe(teamsConnection.id);
      expect(authorizeQuery?.get("read_only")).toBe("true");
      expect(signInBody).toEqual({ code: "the-code", state: "the-state" });

      const footer = section.locator("footer");
      await expect(footer.getByRole("button", { name: "Apply", exact: true })).toBeEnabled();
      await footer.getByRole("button", { name: "Apply", exact: true }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();

      await expect.poll(() => patchBody).toBeDefined();
      expect(patchBody?.skill_ids).toEqual([MOCK_SHAREPOINT_SKILL_ID]);
      expect(patchBody?.secrets).toBeUndefined();
    });

    test("offers the Microsoft sign-in from the Integrations section", async ({ page }) => {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      await mockTeamsAndSetup(page, [teamsConnection]);

      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      await configurationPage.sectionLink("Integrations").click();
      const section = page.locator('section[aria-label="Integrations"]');
      await section.getByRole("button", { name: "Edit", exact: true }).click();
      await section.getByRole("button", { name: "SharePoint" }).click();
      await section.getByLabel("Everything the person signing in can open").check();

      await expect(section.getByRole("list", { name: "Set up the Microsoft Teams app" })).toBeVisible();
      await expect(section.getByRole("button", { name: "Sign in with Microsoft" })).toBeDisabled();
      await section.getByLabel("Read and write", { exact: true }).check();
      await expect(section.getByRole("button", { name: "Sign in with Microsoft" })).toBeEnabled();
      await expect(section.getByRole("button", { name: "Apply", exact: true })).toBeDisabled();
    });

    test("defaults to only the sites you choose", async ({ page }) => {
      const section = await openSkillsWithSharePoint(page, [teamsConnection]);

      await expect(section.getByLabel("Only sites you choose")).toBeChecked();
      await expect(section.getByLabel("SharePoint site address")).toBeVisible();
      await expect(section.getByRole("button", { name: "Sign in as an administrator to grant sites" })).toBeVisible();
      await expect(section.getByRole("button", { name: "Sign in with Microsoft" })).toHaveCount(0);
    });

    test("keeps an agent signed in as a person on that mode", async ({ page }) => {
      const section = await openSkillsWithSharePoint(
        page,
        [teamsConnection],
        [{ ...mockAgent, status: "STOPPED", skills: [] }],
        { email: "someone@contoso.com", read_only: false, mode: "delegated", sites: [] },
      );

      await expect(section.getByLabel("Everything the person signing in can open")).toBeChecked();
      await expect(section.getByLabel("SharePoint site address")).toHaveCount(0);
    });

    test("sets up the Teams app for selected sites", async ({ page }) => {
      const section = await openSkillsWithSharePoint(page, [teamsConnection]);
      await section.getByLabel("Only sites you choose").check();
      const guide = section.getByRole("list", { name: "Set up the Microsoft Teams app" });

      await expect(guide.getByText("Application permissions").first()).toBeVisible();
      await expect(guide.getByText("Sites.Selected").first()).toBeVisible();
      // The administrator's grant sign-in needs this one, as a delegated permission.
      await expect(guide.getByText("Delegated permissions").first()).toBeVisible();
      await expect(guide.getByText("Sites.FullControl.All").first()).toBeVisible();
      await expect(guide.getByText("Sites.ReadWrite.All")).toHaveCount(0);
      await expect(guide.getByText(REDIRECT_URI)).toBeVisible();
      await expect(guide.getByRole("button", { name: "Approve as an administrator" })).toBeVisible();
      // The app allows public client flows, so device code sign-in must be blocked for it.
      await expect(guide.getByText("Block device code sign-in", { exact: false })).toBeVisible();
      await expect(guide.getByText("only these permissions", { exact: false })).toBeVisible();
    });

    test("grants selected sites with an administrator's sign-in", async ({ page }) => {
      const signedInAgent = {
        ...mockAgent,
        status: "STOPPED",
        skills: [],
        secrets: [{ provider: "sharepoint", secret_name: "SharePoint credential", shared_credential_id: null }],
      };
      const section = await openSkillsWithSharePoint(
        page,
        [teamsConnection],
        [{ ...mockAgent, status: "STOPPED", skills: [] }, signedInAgent],
      );
      let authorizeQuery: URLSearchParams | undefined;
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint/authorize-url*`,
        async (route) => {
          const url = new URL(route.request().url());
          authorizeQuery = url.searchParams;
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              authorize_url: `${url.origin}/api/v1/integrations/microsoft/callback?code=the-code&state=the-state`,
            }),
          });
        },
      );
      await page.context().route("**/api/v1/integrations/microsoft/callback*", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "text/html",
          body: `<script>window.opener.postMessage({type: "microsoft-oauth", code: "the-code", state: "the-state"}, window.location.origin); window.close();</script>`,
        });
      });
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint/sign-in`,
        async (route) => {
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              email: "admin@contoso.com",
              read_only: false,
              mode: "selected_sites",
              sites: [FINANCE, LEGAL],
            }),
          });
        },
      );

      await section.getByLabel("Only sites you choose").check();
      await section.getByLabel("Read and write", { exact: true }).check();
      const grant = section.getByRole("button", { name: "Sign in as an administrator to grant sites" });
      await expect(grant).toBeDisabled();

      const siteInput = section.getByLabel("SharePoint site address");
      await siteInput.fill(`${FINANCE}/Shared%20Documents/Forms/AllItems.aspx`);
      await section.getByRole("button", { name: "Add site" }).click();
      await siteInput.fill(LEGAL);
      await siteInput.press("Enter");
      await expect(section.getByText(FINANCE, { exact: true })).toBeVisible();
      await expect(section.getByText("Not granted yet")).toHaveCount(2);

      await grant.click();

      await expect(section.getByText("Sites granted by admin@contoso.com")).toBeVisible();
      await expect(section.getByText("Not granted yet")).toHaveCount(0);
      expect(authorizeQuery?.get("mode")).toBe("selected_sites");
      expect(authorizeQuery?.getAll("sites")).toEqual([FINANCE, LEGAL]);
      expect(authorizeQuery?.get("read_only")).toBe("false");
    });

    test("can't switch to a person's sign-in until every site is removed", async ({ page }) => {
      const section = await openSkillsWithSharePoint(
        page,
        [teamsConnection],
        [{ ...mockAgent, status: "STOPPED", skills: [] }],
        { email: "admin@contoso.com", read_only: false, mode: "selected_sites", sites: [FINANCE] },
      );

      await expect(section.getByLabel("Everything the person signing in can open")).toBeDisabled();
      await expect(
        section.getByText("To switch to a person's sign-in or remove SharePoint", { exact: false }),
      ).toBeVisible();
      await expect(section.getByRole("button", { name: "Remove all sites" })).toBeVisible();
    });

    test("removes every site with an administrator's sign-in", async ({ page }) => {
      const section = await openSkillsWithSharePoint(
        page,
        [teamsConnection],
        [{ ...mockAgent, status: "STOPPED", skills: [] }],
        { email: "admin@contoso.com", read_only: false, mode: "selected_sites", sites: [FINANCE, LEGAL] },
      );
      let authorizeQuery: URLSearchParams | undefined;
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint/authorize-url*`,
        async (route) => {
          const url = new URL(route.request().url());
          authorizeQuery = url.searchParams;
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              authorize_url: `${url.origin}/api/v1/integrations/microsoft/callback?code=the-code&state=the-state`,
            }),
          });
        },
      );
      await page.context().route("**/api/v1/integrations/microsoft/callback*", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "text/html",
          body: `<script>window.opener.postMessage({type: "microsoft-oauth", code: "the-code", state: "the-state"}, window.location.origin); window.close();</script>`,
        });
      });
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint/sign-in`,
        async (route) => {
          await route.fulfill({ status: 200, contentType: "application/json", body: "null" });
        },
      );

      await section.getByRole("button", { name: "Remove all sites" }).click();

      await expect(section.getByText("Sites granted by admin@contoso.com")).toHaveCount(0);
      await expect(section.getByText(FINANCE, { exact: true })).toHaveCount(0);
      await expect(section.getByText(LEGAL, { exact: true })).toHaveCount(0);
      await expect(section.getByLabel("Everything the person signing in can open")).toBeEnabled();
      expect(authorizeQuery?.get("remove_all")).toBe("true");
      expect(authorizeQuery?.get("mode")).toBe("selected_sites");
      expect(authorizeQuery?.getAll("sites")).toEqual([]);
    });

    test("keeps SharePoint in the Integrations list until its sites are removed", async ({ page }) => {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      await dataSupport.agents.interceptGetAgentRequest({
        body: {
          ...mockAgent,
          status: "STOPPED",
          secrets: [{ provider: "sharepoint", secret_name: "SharePoint credential", shared_credential_id: null }],
        },
      });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      await mockTeamsAndSetup(page, [teamsConnection], {
        email: "admin@contoso.com",
        read_only: false,
        mode: "selected_sites",
        sites: [FINANCE],
      });

      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      await configurationPage.sectionLink("Integrations").click();
      const section = page.locator('section[aria-label="Integrations"]');
      await section.getByRole("button", { name: "Edit", exact: true }).click();

      await section.locator("summary").filter({ hasText: "SharePoint" }).click();
      await expect(section.getByRole("button", { name: "Remove SharePoint", exact: true })).toBeDisabled();
      await expect(section.getByText("Remove all its sites first", { exact: false })).toBeVisible();
    });

    test("warns that sites stay granted when an agent with selected sites is retired", async ({ page }) => {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      await dataSupport.agents.interceptGetAgentRequest({
        body: {
          ...mockAgent,
          status: "STOPPED",
          secrets: [{ provider: "sharepoint", secret_name: "SharePoint credential", shared_credential_id: null }],
        },
      });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      await mockTeamsAndSetup(page, [teamsConnection], {
        email: "admin@contoso.com",
        read_only: false,
        mode: "selected_sites",
        sites: [FINANCE],
      });

      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      await configurationPage.sectionLink("Danger zone").click();
      await page.getByRole("button", { name: "Retire Agent" }).click();

      const dialog = page.getByRole("alertdialog").or(page.getByRole("dialog"));
      await expect(dialog.getByText("stay granted to its Microsoft Teams app", { exact: false })).toBeVisible();
    });

    test("refuses an address that isn't a SharePoint site", async ({ page }) => {
      const section = await openSkillsWithSharePoint(page, [teamsConnection]);
      await section.getByLabel("Only sites you choose").check();

      await section.getByLabel("SharePoint site address").fill("https://example.com/sites/finance");
      await section.getByRole("button", { name: "Add site" }).click();

      await expect(section.getByText("That isn't a SharePoint site address", { exact: false })).toBeVisible();
      await expect(section.getByText("https://example.com/sites/finance", { exact: true })).toHaveCount(0);
    });

    test("shows the granted sites and keeps a removed one until the next administrator sign-in", async ({ page }) => {
      const section = await openSkillsWithSharePoint(
        page,
        [teamsConnection],
        [{ ...mockAgent, status: "STOPPED", skills: [] }],
        { email: "admin@contoso.com", read_only: false, mode: "selected_sites", sites: [FINANCE, LEGAL] },
      );

      await expect(section.getByLabel("Only sites you choose")).toBeChecked();
      await expect(section.getByText(FINANCE, { exact: true })).toBeVisible();
      await expect(section.getByText(LEGAL, { exact: true })).toBeVisible();
      await expect(section.getByText("Sites granted by admin@contoso.com")).toBeVisible();

      await section.getByRole("button", { name: `Remove ${LEGAL}` }).click();

      await expect(section.getByText(LEGAL, { exact: true })).toBeVisible();
      await expect(section.getByText("Access ends at the next administrator sign-in")).toBeVisible();
      await expect(section.getByRole("button", { name: "Sign in as an administrator to grant sites" })).toBeEnabled();
    });

    test("explains what to check when the sign-in window closes early", async ({ page }) => {
      const section = await openSkillsWithSharePoint(page, [teamsConnection]);
      await page.route(
        `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/integrations/sharepoint/authorize-url*`,
        async (route) => {
          const url = new URL(route.request().url());
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({ authorize_url: `${url.origin}/api/v1/integrations/microsoft/callback?closed=1` }),
          });
        },
      );
      // Stands in for Microsoft's own "Need admin approval" page, which the user closes.
      await page.context().route("**/api/v1/integrations/microsoft/callback*", async (route) => {
        await route.fulfill({ status: 200, contentType: "text/html", body: "<script>window.close();</script>" });
      });

      await section.getByLabel("Everything the person signing in can open").check();
      await section.getByLabel("Read-only", { exact: true }).check();
      await section.getByRole("button", { name: "Sign in with Microsoft" }).click();

      await expect(section.getByText("closed before it finished", { exact: false })).toBeVisible();
      await expect(section.getByText("approve SharePoint access", { exact: false }).last()).toBeVisible();
      await expect(section.getByText("Mobile and desktop applications", { exact: false }).last()).toBeVisible();
    });
  });

  test.describe("Retiring", () => {
    async function openRetireDialog(page: Page, providers: Record<string, unknown>[]) {
      const dataSupport = new DataSupport(page);
      const configurationPage = new AgentConfigurationPage(page);
      await dataSupport.auth.interceptRefreshRequest();
      await dataSupport.users.interceptGetUserContextRequest();
      await dataSupport.users.interceptGetOrganizationsRequest();
      await dataSupport.agents.interceptGetAgentRequest({ body: { ...mockAgent, status: "STOPPED" } });
      await dataSupport.agents.interceptGetAgentConfigurationRequest();
      await dataSupport.syncProviders.interceptProviders({ providers });

      await configurationPage.goto(MOCK_AGENT_ID, TEST_ORG_ID);
      await configurationPage.sectionLink("Danger zone").click();
      await page.getByRole("button", { name: "Retire Agent" }).click();
      return page.getByRole("alertdialog").or(page.getByRole("dialog"));
    }

    test("says the Agent's synced folder is deleted too", async ({ page }) => {
      const dialog = await openRetireDialog(page, [
        oneDriveEntry({ connection: activeOneDriveConnection(), can_connect: false }),
      ]);

      await expect(dialog).toContainText("Its folder in OneDrive is deleted too.");
    });

    test("says nothing about a folder when no provider syncs files", async ({ page }) => {
      const dialog = await openRetireDialog(page, [oneDriveEntry()]);

      await expect(dialog).toContainText("This action cannot be undone.");
      await expect(dialog).not.toContainText("Its folder in");
    });
  });
});
