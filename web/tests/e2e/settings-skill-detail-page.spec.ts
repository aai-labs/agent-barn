import { TEST_ORG_ID } from "../constants";
import { expect, test } from "@playwright/test";

import {
  mockCustomSkill,
  mockPlatformSkill,
  MOCK_CUSTOM_SKILL_ID,
  MOCK_PLATFORM_SKILL_ID,
} from "../pages/data-support/skill-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { mockSucceededRun } from "../pages/data-support/playbook-data-support.po";

test.describe("Settings — Skill detail page", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  let dataSupportPage: DataSupport;

  test.beforeEach(async ({ page }) => {
    dataSupportPage = new DataSupport(page);
    await dataSupportPage.auth.interceptRefreshRequest();
    await dataSupportPage.users.interceptGetUserContextRequest();
    await dataSupportPage.users.interceptGetOrganizationsRequest();
  });

  test("built-in skill is read-only: no Edit or Delete, but a Fork for managers", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skillId: MOCK_PLATFORM_SKILL_ID,
      skill: mockPlatformSkill,
      files: [{ path: "github_skill.md", content: "# GitHub" }],
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest({ skillId: MOCK_PLATFORM_SKILL_ID });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_PLATFORM_SKILL_ID}`);

    await expect(page.getByRole("heading", { name: "github" })).toBeVisible();
    await expect(page.getByText("Built in")).toBeVisible();
    await expect(page.getByRole("button", { name: "Fork" })).toBeVisible();
    await expect(page.getByRole("button", { name: /^Edit/ })).not.toBeVisible();
    await expect(page.getByRole("button", { name: "Delete" })).not.toBeVisible();
    await expect(page.getByLabel(/^Content of /)).toHaveText("# GitHub");
  });

  test("forking a built-in skill lands on the fork's draft editor with Save draft enabled", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skillId: MOCK_PLATFORM_SKILL_ID,
      skill: mockPlatformSkill,
      files: [{ path: "github_skill.md", content: "# GitHub" }],
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest({ skillId: MOCK_PLATFORM_SKILL_ID });
    await dataSupportPage.skills.interceptForkSkillRequest();
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skill: { ...mockCustomSkill, name: "github", entryPath: "github_skill.md", hasDraft: true },
      files: [{ path: "github_skill.md", content: "# GitHub" }],
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptGetSkillDraftRequest({
      skillId: MOCK_CUSTOM_SKILL_ID,
      files: [{ path: "github_skill.md", content: "# GitHub" }],
    });
    await dataSupportPage.skills.interceptUpdateSkillRequest();
    await dataSupportPage.skills.interceptUpdateSkillDraftRequest({
      files: [{ path: "github_skill.md", content: "# Edited fork" }],
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_PLATFORM_SKILL_ID}`);
    await page.getByRole("button", { name: "Fork" }).click();
    await page.getByRole("button", { name: "Fork skill" }).click();

    await expect(page).toHaveURL(new RegExp(`settings/skills/${MOCK_CUSTOM_SKILL_ID}\\?edit=1$`));
    const saveDraft = page.getByRole("button", { name: "Save draft" });
    await expect(saveDraft).toBeEnabled();
    const fileInput = page.getByRole("textbox", { name: "Content of github_skill.md" });
    await fileInput.fill("# Edited fork");
    await expect(page.getByRole("button", { name: "Discard" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish" })).not.toBeVisible();
    await expect(fileInput).toHaveValue("# Edited fork");
    await saveDraft.click();
    await expect(fileInput).toHaveValue("# Edited fork");
  });

  test("reloading ?edit=1 hydrates the editor from the persisted draft, not the published version", async ({
    page,
  }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skill: { ...mockCustomSkill, hasDraft: true },
      files: [{ path: "SKILL.md", content: "# Published" }],
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptGetSkillDraftRequest({
      files: [{ path: "SKILL.md", content: "# Unsaved draft edits" }],
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}?edit=1`);

    const fileInput = page.getByRole("textbox", { name: "Content of SKILL.md" });
    await expect(fileInput).toHaveValue("# Unsaved draft edits");
    await expect(page.getByRole("button", { name: "Discard" })).toBeVisible();
  });

  test("returning to the editor waits for a new draft instead of using cached published files", async ({ page }) => {
    const route = `/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}?edit=1`;
    const detailPath = `**/api/v1/organizations/*/skills/${MOCK_CUSTOM_SKILL_ID}/files`;
    const publishedFiles = [{ path: "SKILL.md", content: "# Published content" }];
    const stagedFiles = [{ path: "SKILL.md", content: "# Staged by another manager" }];
    let anotherManagerCreatedDraft = false;
    let finishDetail = () => {};
    const holdDetail = new Promise<void>((resolve) => {
      finishDetail = resolve;
    });
    await page.route(detailPath, async (request) => {
      if (anotherManagerCreatedDraft) await holdDetail;
      await request.fulfill({
        json: {
          ...mockCustomSkill,
          hasDraft: anotherManagerCreatedDraft,
          description: "Published description",
          requiredProviders: ["github"],
          files: publishedFiles,
        },
      });
    });
    await dataSupportPage.skills.interceptGetSkillsRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptGetSkillDraftRequest({
      description: "Staged description",
      requiredProviders: ["sharepoint"],
      files: stagedFiles,
    });

    await page.goto(route);
    const editor = page.getByRole("textbox", { name: "Content of SKILL.md" });
    await expect(editor).toHaveValue(publishedFiles[0].content);
    await page.getByRole("main").getByRole("link", { name: "Skills", exact: true }).click();
    await expect(page).toHaveURL(/tab=skills/);
    anotherManagerCreatedDraft = true;

    try {
      await Promise.all([page.waitForRequest(detailPath), page.goBack({ waitUntil: "commit" })]);
      await expect(page.getByRole("status").getByText("Loading draft…")).toBeVisible();
    } finally {
      finishDetail();
    }
    await expect(editor).toHaveValue(stagedFiles[0].content);
    await expect(page.getByRole("textbox", { name: /Description/ })).toHaveValue("Staged description");
  });

  test("retrying a failed skill refresh hydrates the latest draft", async ({ page }) => {
    const route = `/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}?edit=1`;
    const detailPath = `**/api/v1/organizations/*/skills/${MOCK_CUSTOM_SKILL_ID}/files`;
    const publishedFiles = [{ path: "SKILL.md", content: "# Published content" }];
    const stagedFiles = [{ path: "SKILL.md", content: "# Staged content" }];
    let phase: "published" | "offline" | "draft" = "published";

    await page.route(detailPath, async (request) => {
      if (phase === "offline") {
        await request.fulfill({ status: 503, json: { detail: "Temporarily unavailable" } });
        return;
      }
      await request.fulfill({
        json: {
          ...mockCustomSkill,
          hasDraft: phase === "draft",
          description: "Published description",
          requiredProviders: ["github"],
          files: publishedFiles,
        },
      });
    });
    await dataSupportPage.skills.interceptGetSkillsRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptGetSkillDraftRequest({
      description: "Staged description",
      requiredProviders: ["sharepoint"],
      files: stagedFiles,
    });

    await page.goto(route);
    const editor = page.getByRole("textbox", { name: "Content of SKILL.md" });
    const saveDraft = page.getByRole("button", { name: "Save draft" });
    await expect(editor).toHaveValue(publishedFiles[0].content);
    await page.getByRole("main").getByRole("link", { name: "Skills", exact: true }).click();
    await expect(page).toHaveURL(/tab=skills/);
    phase = "offline";

    await Promise.all([page.waitForRequest(detailPath), page.goBack({ waitUntil: "commit" })]);
    const retry = page.getByRole("button", { name: "Retry", exact: true });
    await expect(retry).toBeVisible();
    await expect(saveDraft).not.toBeVisible();
    phase = "draft";
    await retry.click();

    await expect(editor).toHaveValue(stagedFiles[0].content);
    await expect(page.getByRole("textbox", { name: /Description/ })).toHaveValue("Staged description");
    await expect(saveDraft).toBeEnabled();
  });

  for (const entry of ["direct link", "Draft tab"] as const) {
    test(`recovers staged metadata from the ${entry} and keeps publishing explicit`, async ({ page }) => {
      const route = `/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`;
      // The edited version adds a provider in one case and clears both fields in the other.
      const description = entry === "direct link" ? "Staged draft description" : null;
      const requiredProviders = entry === "direct link" ? ["sharepoint"] : [];
      const files = [{ path: "SKILL.md", content: "# Staged draft" }];
      const draft = { description, requiredProviders, files };

      await dataSupportPage.skills.interceptGetSkillFilesRequest({
        skill: {
          ...mockCustomSkill,
          hasDraft: true,
          description: "Published description",
          requiredProviders: ["github"],
        },
        files: [{ path: "SKILL.md", content: "# Published content" }],
      });
      await dataSupportPage.skills.interceptGetSkillVersionsRequest();
      let finishLoading = () => {};
      const waitForReply =
        entry === "direct link"
          ? new Promise<void>((resolve) => {
              finishLoading = resolve;
            })
          : undefined;
      await dataSupportPage.skills.interceptGetSkillDraftRequest({ ...draft, waitForReply });
      await dataSupportPage.skills.interceptStartSkillDraftRequest(draft);
      await dataSupportPage.skills.interceptUpdateSkillDraftRequest(draft);
      let publishCalls = 0;
      await page.route(`**/api/v1/organizations/*/skills/${MOCK_CUSTOM_SKILL_ID}/draft/publish`, async (route) => {
        expect(route.request().method()).toBe("POST");
        publishCalls++;
        await route.fulfill({ json: { ...mockCustomSkill, version: 2, hasDraft: false } });
      });

      if (entry === "direct link") {
        try {
          await page.goto(`${route}?edit=1`);
          await expect(page.getByText("Loading draft…")).toBeVisible();
          await expect(page.getByRole("button", { name: "Save draft" })).not.toBeVisible();
        } finally {
          finishLoading();
        }
      } else {
        await page.goto(route);
        await page.getByRole("button", { name: "Draft", exact: true }).click();
        await page.getByRole("button", { name: "Edit", exact: true }).click();
      }

      await expect(page.getByRole("textbox", { name: "Content of SKILL.md" })).toHaveValue(files[0].content);
      await expect(page.getByRole("textbox", { name: /Description/ })).toHaveValue(description ?? "");
      const save = page.waitForRequest((request) => request.url().endsWith("/draft") && request.method() === "PATCH");
      await page.getByRole("button", { name: "Save draft" }).click();
      expect((await save).postDataJSON()).toMatchObject({ description, required_providers: requiredProviders, files });
      expect(publishCalls).toBe(0);

      await page.getByRole("button", { name: "Review draft" }).click();
      await page.getByRole("button", { name: "Publish", exact: true }).click();
      await expect(page.getByRole("button", { name: "Publish this version" })).toBeVisible();
      expect(publishCalls).toBe(0);
      await page.getByRole("button", { name: "Publish this version" }).click();
      await expect.poll(() => publishCalls).toBe(1);
    });
  }

  test("custom skill shows Edit and lineage Delete actions", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);

    await expect(page.getByRole("heading", { name: mockCustomSkill.name })).toBeVisible();
    await expect(page.getByRole("button", { name: "Edit" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Delete", exact: true })).toBeEnabled();
  });

  test("Delete confirmation removes the lineage and returns to the skills list", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptDeleteSkillRequest();
    await dataSupportPage.skills.interceptGetSkillsRequest({ body: [mockPlatformSkill] });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);
    await page.getByRole("button", { name: "Delete", exact: true }).click();
    await expect(page.getByText(`Permanently delete ${mockCustomSkill.name}`)).toBeVisible();
    await page.getByRole("button", { name: "Delete skill" }).click();

    await expect(page).toHaveURL(new RegExp("/settings[?]tab=skills$"));
  });

  test("lineage Delete is disabled while an Agent uses the Skill", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skill: { ...mockCustomSkill, isAssignedToAgent: true },
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);

    await expect(page.getByRole("button", { name: "Delete", exact: true })).toBeDisabled();
  });

  test("back link returns to the skills tab", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);
    await expect(page.getByRole("main").getByRole("link", { name: "Skills" })).toHaveAttribute(
      "href",
      `/dashboard/${TEST_ORG_ID}/settings?tab=skills`,
    );
  });

  test("clicking Edit starts a draft and shows Discard and Save draft (no Publish in the editor)", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptStartSkillDraftRequest();

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);
    await page.getByRole("button", { name: "Edit" }).click();

    await expect(page.getByRole("textbox", { name: "Content of SKILL.md" })).toHaveValue("# My tool");
    await expect(page.getByRole("button", { name: "Discard" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Save draft" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish" })).not.toBeVisible();
  });

  test("Save draft calls the draft and metadata update endpoints", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptStartSkillDraftRequest();
    await dataSupportPage.skills.interceptUpdateSkillRequest();

    let draftUpdateCalled = false;
    const skillUpdateRequest = page.waitForRequest(
      (request) => request.url().endsWith(`/skills/${MOCK_CUSTOM_SKILL_ID}`) && request.method() === "PATCH",
    );
    await page.route(`**/api/v1/organizations/*/skills/${MOCK_CUSTOM_SKILL_ID}/draft`, async (route) => {
      if (route.request().method() !== "PATCH") {
        await route.fallback();
        return;
      }
      draftUpdateCalled = true;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          skill_id: MOCK_CUSTOM_SKILL_ID,
          files: [{ path: "SKILL.md", content: "# Edited" }],
          description: null,
          required_providers: [],
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        }),
      });
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);
    await page.getByRole("button", { name: "Edit" }).click();
    await page.getByRole("textbox", { name: "Name" }).fill("Renamed tool");
    await page.getByRole("textbox", { name: "Content of SKILL.md" }).fill("# Edited");
    await page.getByRole("button", { name: "Save draft" }).click();

    await expect(page.getByRole("textbox", { name: "Content of SKILL.md" })).toHaveValue("# Edited");
    await expect(page.getByText("Renamed tool v2 draft saved.")).toBeVisible();
    expect(draftUpdateCalled).toBe(true);
    expect((await skillUpdateRequest).postDataJSON()).toEqual({ name: "Renamed tool" });
  });

  test("Discard removes the draft and returns to read-only view", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptStartSkillDraftRequest();
    await dataSupportPage.skills.interceptDiscardSkillDraftRequest();

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);
    await page.getByRole("button", { name: "Edit" }).click();
    await expect(page.getByRole("button", { name: "Discard" })).toBeVisible();

    await page.getByRole("button", { name: "Discard" }).click();
    await page.getByRole("button", { name: "Discard draft" }).click();

    await expect(page.getByRole("button", { name: "Edit" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Discard" })).not.toBeVisible();
  });

  test("Publish from the read-only view publishes the draft", async ({ page }) => {
    let hasDraft = true;
    await page.route(`**/api/v1/organizations/*/skills/${MOCK_CUSTOM_SKILL_ID}/files`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...mockCustomSkill,
          hasDraft,
          files: [{ path: "SKILL.md", content: "# My tool" }],
        }),
      });
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptGetSkillDraftRequest();
    await page.route(`**/api/v1/organizations/*/skills/${MOCK_CUSTOM_SKILL_ID}/draft/publish`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      hasDraft = false;
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({ ...mockCustomSkill, version: 2, hasDraft: false }),
      });
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);

    // Edit and Publish are in the Files card header, shown only on the Draft tab
    await page.getByRole("button", { name: "Draft" }).click();
    await expect(page.getByRole("button", { name: "Edit" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Publish", exact: true }).click();
    await page.getByRole("button", { name: "Publish this version" }).click();

    // After publish, the draft is gone so the Draft tab and Publish button disappear
    await expect(page.getByRole("button", { name: "Draft" })).not.toBeVisible();
    await expect(page.getByRole("button", { name: "Publish", exact: true })).not.toBeVisible();
  });

  test("version selector switches to a historical version's read-only content", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest({
      versions: [
        { version: 2, created_by: null, created_at: "2026-01-02T00:00:00Z", is_pinned_by_agent: false },
        { version: 1, created_by: null, created_at: "2026-01-01T00:00:00Z", is_pinned_by_agent: false },
      ],
    });
    await dataSupportPage.skills.interceptGetSkillVersionRequest({
      version: 1,
      files: [{ path: "SKILL.md", content: "# Version one" }],
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);
    await page.getByRole("combobox", { name: "Version" }).click();
    await page.getByRole("option", { name: "Version v1", exact: true }).click();

    await expect(page.getByLabel("Content of SKILL.md")).toHaveText("# Version one");
  });

  test("history section lists versions with no restore action", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    await dataSupportPage.skills.interceptGetSkillVersionsRequest({
      versions: [
        { version: 2, created_by: null, created_at: "2026-01-02T00:00:00Z", is_pinned_by_agent: false },
        { version: 1, created_by: null, created_at: "2026-01-01T00:00:00Z", is_pinned_by_agent: false },
      ],
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);
    await page.getByRole("button", { name: "Version history" }).click();

    await expect(page.getByText("Version 2")).toBeVisible();
    await expect(page.getByText("Version 1")).toBeVisible();
    await expect(page.getByText("Current")).toBeVisible();
    await expect(page.getByRole("button", { name: /restore/i })).not.toBeVisible();
  });

  test("history section deletes a historical version after confirmation", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest();
    let versions: Record<string, unknown>[] = [
      { version: 2, created_by: null, created_at: "2026-01-02T00:00:00Z", is_pinned_by_agent: false },
      { version: 1, created_by: null, created_at: "2026-01-01T00:00:00Z", is_pinned_by_agent: false },
    ];
    await page.route(`**/api/v1/organizations/*/skills/${MOCK_CUSTOM_SKILL_ID}/versions`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(versions),
      });
    });
    let deleteCalled = false;
    await page.route(`**/api/v1/organizations/*/skills/${MOCK_CUSTOM_SKILL_ID}/versions/1`, async (route) => {
      if (route.request().method() !== "DELETE") {
        await route.fallback();
        return;
      }
      deleteCalled = true;
      versions = versions.filter((v) => v.version !== 1);
      await route.fulfill({ status: 204, body: "" });
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);
    await page.getByRole("button", { name: "Version history" }).click();

    await expect(page.getByRole("button", { name: "Delete version 1" })).toBeEnabled();
    await page.getByRole("button", { name: "Delete version 1" }).click();
    await page.getByRole("button", { name: "Delete version" }).click();

    expect(deleteCalled).toBe(true);
    await expect(page.getByRole("button", { name: "Delete version 1" })).not.toBeVisible();
    await expect(page.getByRole("button", { name: "Delete version 2" })).toBeVisible();
  });

  test("a playbook draft names its source Agent and what to check before publishing", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skill: { ...mockCustomSkill, hasDraft: true },
      files: [{ path: "SKILL.md", content: "# Refunds playbook" }],
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptGetSkillDraftRequest();
    const playbooks = await dataSupportPage.playbooks.intercept({
      runs: [mockSucceededRun({ skill_id: MOCK_CUSTOM_SKILL_ID, source_agent_name: "Sally" })],
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);

    const source = page.getByRole("region", { name: "Playbook source" });
    await expect(source).toContainText("Playbook extracted from Sally");
    await expect(source).toContainText("20 conversations");
    await expect(source).toContainText("Before publishing the draft");
    await expect(source).toContainText("visible to every member of the Organization");
    const lookup = playbooks.requests.find((request) => request.url.pathname.endsWith("/playbook-extractions"));
    expect(lookup?.url.searchParams.get("skill_id")).toBe(MOCK_CUSTOM_SKILL_ID);
  });

  test("a Skill no playbook run wrote shows no playbook source", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skill: mockCustomSkill,
      files: [{ path: "SKILL.md", content: "# My tool" }],
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.playbooks.intercept();

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);

    await expect(page.getByRole("heading", { name: mockCustomSkill.name })).toBeVisible();
    await expect(page.getByRole("region", { name: "Playbook source" })).toHaveCount(0);
  });

  test("a playbook's Skill page says it is the role playbook and leads to the run's conventions", async ({ page }) => {
    await dataSupportPage.skills.interceptGetSkillFilesRequest({
      skill: { ...mockCustomSkill, hasDraft: true },
      files: [{ path: "SKILL.md", content: "# Refunds playbook" }],
    });
    await dataSupportPage.skills.interceptGetSkillVersionsRequest();
    await dataSupportPage.skills.interceptGetSkillDraftRequest();
    await dataSupportPage.orgTemplates.interceptGetLineages();
    await dataSupportPage.playbooks.intercept({
      runs: [
        mockSucceededRun({
          skill_id: MOCK_CUSTOM_SKILL_ID,
          source_agent_name: "Sally",
          convention_count: 1,
          conventions: [{ rule: "Use Vilnius time for dates and deadlines.", conversations: 4 }],
        }),
      ],
    });

    await page.goto(`/dashboard/${TEST_ORG_ID}/settings/skills/${MOCK_CUSTOM_SKILL_ID}`);

    const source = page.getByRole("region", { name: "Playbook source" });
    await expect(source).toContainText("role playbook: how Sally does its job");
    await expect(page.getByTestId("playbook-conventions-pointer")).toContainText(
      "The same run proposed 1 organization convention:",
    );
    await source.getByRole("button", { name: "Review conventions" }).click();

    await expect(page.getByRole("dialog")).toContainText("Organization conventions");
    await expect(page.getByRole("textbox", { name: "Convention 1" })).toHaveValue(
      "Use Vilnius time for dates and deadlines.",
    );
  });
});
