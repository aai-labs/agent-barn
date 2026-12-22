import { expect, test } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { DataSupport } from "../pages/data-support/data-support.po";
import {
  MOCK_PLATFORM_TEMPLATE_SKILL_ID,
  mockPlatformTemplateDraft,
  mockPlatformTemplatePublished,
  mockPlatformTemplatePublishedV1,
  mockTemplateCheck,
  mockTemplateConflict,
} from "../pages/data-support/platform-template-data-support.po";

test.describe("Platform Template Admin", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("lists platform templates, saves, and publishes an existing draft", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetDraft();
    await data.platformTemplates.interceptGetGlobalSkills({
      body: [
        {
          id: MOCK_PLATFORM_TEMPLATE_SKILL_ID,
          organization_id: null,
          name: "github",
          source: "aai_cli",
          required_providers: ["github"],
          tools_pointer: null,
          version: 1,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
    });
    await data.platformTemplates.interceptUpdateDraft();
    await data.platformTemplates.interceptPublishDraft();

    await page.goto("/dashboard/platform/templates");

    await expect(page.getByRole("heading", { name: /platform templates/i })).toBeVisible();
    await expect(page.getByRole("button", { name: /code reviewer/i })).toBeVisible();
    await expect(page.getByText("Draft", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: /code reviewer/i }).click();
    await expect(page).toHaveURL(/\/dashboard\/platform\/templates\/code-reviewer$/);
    await expect(page.getByRole("heading", { name: "Code Reviewer" })).toBeVisible();
    await expect(page.getByText("Current", { exact: true })).toBeVisible();
    await expect(page.getByLabel("SOUL.md content")).toHaveText(/careful code reviewer/);
    await expect(page.getByRole("tab", { name: "SOUL.md", exact: true })).toHaveAttribute("data-state", "active");
    await page.getByRole("tab", { name: "IDENTITY.md", exact: true }).click();
    await expect(page.getByLabel("IDENTITY.md content")).toHaveText(/# Identity/);
    await page.getByRole("tab", { name: "SOUL.md", exact: true }).click();
    const publishedVersion = page.getByRole("combobox", {
      name: "Published version",
    });
    await expect(publishedVersion).toHaveText("v2");
    await publishedVersion.click();
    await page.getByRole("option", { name: "v1", exact: true }).click();
    await expect(publishedVersion).toHaveText("v1");
    await expect(page.getByText("Historical", { exact: true })).toBeVisible();
    await expect(page.getByLabel("SOUL.md content")).toHaveText(/version one/);
    await publishedVersion.click();
    await page.getByRole("option", { name: "v2", exact: true }).click();
    await expect(page.getByText("Current", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: /continue editing draft/i }).click();
    await expect(page.getByRole("button", { name: /view published version/i })).toBeVisible();
    await page.getByRole("button", { name: /view published version/i }).click();
    await expect(page.getByText("Current", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: /continue editing draft/i })).toBeVisible();

    await page.getByRole("button", { name: /continue editing draft/i }).click();
    await expect(page.getByRole("tab", { name: "SOUL.md", exact: true })).toHaveAttribute("data-state", "active");
    await page.getByRole("tab", { name: "IDENTITY.md", exact: true }).click();
    await expect(page.getByLabel("IDENTITY.md content")).toHaveValue(/# Identity/);
    await page.getByRole("tab", { name: "SOUL.md", exact: true }).click();
    await expect(page.getByLabel("SOUL.md content")).toHaveValue(/careful code reviewer/);

    await page.getByLabel("Description").fill("Updated from the Platform Admin UI.");

    await page.getByRole("button", { name: /view published version/i }).click();
    const leaveDraftDialog = page.getByRole("dialog");
    await expect(leaveDraftDialog.getByRole("heading", { name: "Leave draft editing?" })).toBeVisible();
    await leaveDraftDialog.getByRole("button", { name: "Cancel" }).click();
    await expect(leaveDraftDialog).not.toBeVisible();

    await page.getByRole("button", { name: "Platform templates" }).click();
    const closeDialog = page.getByRole("dialog");
    await expect(closeDialog.getByRole("heading", { name: "Close without saving?" })).toBeVisible();
    await closeDialog.getByRole("button", { name: "Cancel" }).click();
    await expect(closeDialog).not.toBeVisible();

    await page.getByRole("button", { name: /save draft/i }).click();
    await expect(page.getByText("Draft saved.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish", exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Discard", exact: true }).click();
    const discardDialog = page.getByRole("dialog");
    await expect(discardDialog.getByRole("heading", { name: "Discard draft?" })).toBeVisible();
    await discardDialog.getByRole("button", { name: "Cancel" }).click();
    await expect(discardDialog).not.toBeVisible();

    await page.getByRole("button", { name: "Publish", exact: true }).click();
    const publishDialog = page.getByRole("dialog");
    await expect(publishDialog).toBeVisible();
    await expect(publishDialog.getByRole("heading", { name: "Publish platform template?" })).toBeVisible();
    await expect(publishDialog.getByText(/new immutable version/)).toBeVisible();
    await publishDialog.getByRole("button", { name: "Publish template" }).click();
    await expect(page).toHaveURL(/\/dashboard\/platform\/templates$/);
    await page.getByRole("button", { name: "New template" }).click();
    await expect(page).toHaveURL(/\/dashboard\/platform\/templates\/new$/);
    await expect(page.getByRole("heading", { name: "New platform template" })).toBeVisible();
    await expect(page.getByLabel("Template name")).toBeVisible();
  });

  test("shows the start-draft action when a lineage has no draft", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages({
      body: [
        {
          template_key: "general-purpose",
          template_name: "General Purpose",
          latest_published_version: 1,
          has_draft: false,
        },
      ],
    });
    await data.platformTemplates.interceptGetVersions({
      templateKey: "general-purpose",
      body: [
        {
          ...mockPlatformTemplatePublished,
          template_key: "general-purpose",
          template_name: "General Purpose",
          version: 2,
        },
        {
          ...mockPlatformTemplatePublishedV1,
          template_key: "general-purpose",
          template_name: "General Purpose",
        },
      ],
    });
    await data.platformTemplates.interceptGetDraft({
      body: {
        ...mockPlatformTemplateDraft,
        template_key: "general-purpose",
        template_name: "General Purpose",
        soul_md: "You are a careful code reviewer from version one.",
      },
    });
    await data.platformTemplates.interceptStartDraft({
      templateKey: "general-purpose",
      body: {
        ...mockPlatformTemplateDraft,
        template_key: "general-purpose",
        template_name: "General Purpose",
        soul_md: "You are a careful code reviewer from version one.",
      },
    });
    await data.platformTemplates.interceptGetGlobalSkills();

    let draftRequestCount = 0;
    page.on("request", (request) => {
      if (request.url().includes("/api/v1/platform/templates/general-purpose/draft")) {
        draftRequestCount += 1;
      }
    });

    await page.goto("/dashboard/platform/templates/general-purpose");

    await expect(page.getByRole("heading", { name: "General Purpose" })).toBeVisible();
    await expect(page.getByText("Current", { exact: true })).toBeVisible();
    const publishedVersion = page.getByRole("combobox", {
      name: "Published version",
    });
    await publishedVersion.click();
    await page.getByRole("option", { name: "v1", exact: true }).click();
    await expect(page.getByText("Historical", { exact: true })).toBeVisible();
    await expect(page.getByLabel("SOUL.md content")).toHaveText(/version one/);
    await expect(page.getByRole("button", { name: "Restore v1 as draft" })).toBeVisible();
    await expect(page.getByText("Loading draft…")).not.toBeVisible();
    expect(draftRequestCount).toBe(0);

    await page.getByRole("button", { name: "Restore v1 as draft" }).click();
    await expect(page.getByRole("button", { name: "Save draft" })).toBeVisible();
    await expect(page.getByRole("tab", { name: "SOUL.md", exact: true })).toHaveAttribute("data-state", "active");
    await expect(page.getByRole("textbox", { name: "SOUL.md content" })).toHaveValue(/version one/);
  });

  test("opens a platform template when no organizations exist", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({
      userContext: { ...UserContext, organization_users: [] },
    });
    await data.users.interceptGetOrganizationsRequest({
      body: { page: 1, page_size: 20, total: 0, items: [] },
    });
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetDraft();
    await data.platformTemplates.interceptGetGlobalSkills();

    await page.goto("/dashboard/platform/templates");
    await page.getByRole("button", { name: /code reviewer/i }).click();

    await expect(page).toHaveURL(/\/dashboard\/platform\/templates\/code-reviewer$/);
    await expect(page.getByRole("heading", { name: "Code Reviewer" })).toBeVisible();
    await expect(page.getByText("We couldn't load this dashboard page")).not.toBeVisible();
  });

  test("saving a draft checks it, names the conflicting line and hides it while editing", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetDraft();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptUpdateDraft();
    await data.platformTemplates.interceptCheck({ source: "published" });
    await data.platformTemplates.interceptCheck({
      source: "draft",
      answers: [
        mockTemplateCheck,
        { ...mockTemplateCheck, status: "RUNNING", finished_at: null },
        { ...mockTemplateCheck, conflicts: [mockTemplateConflict] },
      ],
    });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    const check = page.getByRole("region", { name: "Conflict check" });
    await expect(check.getByText("No conflicts found", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /continue editing draft/i }).click();
    await expect(check.getByText("No conflicts found", { exact: true })).toBeVisible();

    await page.getByLabel("SOUL.md content").fill("You review code and post a summary.");
    await expect(check.getByText("Save the draft to check it")).toBeVisible();
    await expect(check.getByText(/model provider/)).toBeVisible();

    await page.getByRole("button", { name: /save draft/i }).click();
    await expect(check.getByText("Checking for conflicts with the platform rules")).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish", exact: true })).toBeEnabled();

    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();
    await expect(check.getByText(mockTemplateConflict.quote)).toBeVisible();
    await expect(check.getByText(`Platform rule: ${mockTemplateConflict.rule}`)).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish", exact: true })).toBeEnabled();

    await check.getByRole("button", { name: "HEARTBEAT.md, line 3" }).click();
    await expect(page.getByRole("tab", { name: "HEARTBEAT.md", exact: true })).toHaveAttribute("data-state", "active");

    await page.getByLabel("HEARTBEAT.md content").fill("If nothing changed, reply NO_REPLY.");
    await expect(check.getByText(mockTemplateConflict.quote)).not.toBeVisible();
  });

  test("checks published text on request and offers another try when a check fails", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptCheck({
      source: "published",
      answers: [
        { ...mockTemplateCheck, status: "NOT_CHECKED", finished_at: null },
        { ...mockTemplateCheck, status: "FAILED", error_code: "spend_limit_reached" },
        mockTemplateCheck,
      ],
    });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    const check = page.getByRole("region", { name: "Conflict check" });
    await check.getByRole("button", { name: "Check now" }).click();
    await expect(check.getByText("Checking for conflicts with the platform rules")).toBeVisible();
    await expect(check.getByText(/The spending limit for checks has been reached/)).toBeVisible();

    await check.getByRole("button", { name: "Try again" }).click();
    await expect(check.getByText("No conflicts found", { exact: true })).toBeVisible();

    await page.getByRole("combobox", { name: "Published version" }).click();
    await page.getByRole("option", { name: "v1", exact: true }).click();
    await expect(check).not.toBeVisible();
  });

  test("starts a check again after it could not be started", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptCheck({
      source: "published",
      answers: [{ ...mockTemplateCheck, status: "NOT_CHECKED", finished_at: null }, mockTemplateCheck],
      failedStarts: 1,
    });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    const check = page.getByRole("region", { name: "Conflict check" });
    await check.getByRole("button", { name: "Check now" }).click();
    await expect(check.getByText("Couldn't start the check")).toBeVisible();

    await check.getByRole("button", { name: "Retry" }).click();
    await expect(check.getByText("Checking for conflicts with the platform rules")).toBeVisible();
    await expect(check.getByText("No conflicts found", { exact: true })).toBeVisible();
  });

  test("shows the check of newly saved text after an earlier check could not be started", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetDraft();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptUpdateDraft();
    await data.platformTemplates.interceptCheck({ source: "published" });
    await data.platformTemplates.interceptCheck({
      source: "draft",
      answers: [{ ...mockTemplateCheck, status: "NOT_CHECKED", finished_at: null }, mockTemplateCheck],
      failedStarts: 1,
    });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    const check = page.getByRole("region", { name: "Conflict check" });
    await page.getByRole("button", { name: /continue editing draft/i }).click();
    await check.getByRole("button", { name: "Check now" }).click();
    await expect(check.getByText("Couldn't start the check")).toBeVisible();

    await page.getByLabel("SOUL.md content").fill("You review code and post a summary.");
    await page.getByRole("button", { name: /save draft/i }).click();
    await expect(check.getByText("No conflicts found", { exact: true })).toBeVisible();
  });

  const FILLER = Array.from({ length: 150 }, (_, index) => `Step ${index + 1}.`).join("\n");
  const longConflict = { ...mockTemplateConflict, first_line: 152, last_line: 152 };
  const longText = `${mockTemplateConflict.quote.slice(0, 10)}\n${FILLER}\n${mockTemplateConflict.quote}\n${FILLER}`;

  test("shows a conflict's line in the editor and in the published view", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions({
      body: [{ ...mockPlatformTemplatePublished, heartbeat_md: longText }],
    });
    await data.platformTemplates.interceptGetDraft({
      body: { ...mockPlatformTemplateDraft, heartbeat_md: longText.replaceAll("\n", "\r\n") },
    });
    await data.platformTemplates.interceptGetGlobalSkills();
    for (const source of ["published", "draft"] as const) {
      await data.platformTemplates.interceptCheck({
        source,
        answers: [{ ...mockTemplateCheck, conflicts: [longConflict] }],
      });
    }

    await page.goto("/dashboard/platform/templates/code-reviewer");
    const line = page.getByRole("button", { name: "HEARTBEAT.md, line 152", exact: true });
    await line.click();
    const published = await page.evaluate(() => {
      const selection = window.getSelection()!;
      const { top, bottom } = selection.getRangeAt(0).getBoundingClientRect();
      return { text: selection.toString(), visible: top >= 0 && bottom <= window.innerHeight };
    });
    expect(published).toEqual({ text: mockTemplateConflict.quote, visible: true });

    await page.getByRole("button", { name: /continue editing draft/i }).click();
    await line.click();
    const box = page.getByRole("textbox", { name: "HEARTBEAT.md content" });
    await expect(box).toBeFocused();
    const edited = await box.evaluate((element: HTMLTextAreaElement) => {
      const lineTop = 151 * parseFloat(getComputedStyle(element).lineHeight);
      return {
        text: element.value.slice(element.selectionStart, element.selectionEnd),
        visible: lineTop >= element.scrollTop && lineTop <= element.scrollTop + element.clientHeight,
      };
    });
    expect(edited).toEqual({ text: mockTemplateConflict.quote, visible: true });
    await expect(box).toBeInViewport({ ratio: 0.5 });
  });

  test("dismisses a conflict, shows it again on request and undoes it", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptDismissals();
    const other = { ...mockTemplateConflict, id: "conflict-soul", file: "SOUL.md", first_line: 1, last_line: 1 };
    const open = { ...mockTemplateCheck, conflicts: [mockTemplateConflict, other] };
    const dismissed = { ...mockTemplateCheck, conflicts: [{ ...mockTemplateConflict, dismissed: true }, other] };
    await data.platformTemplates.interceptCheck({ source: "published", answers: [open, dismissed, open] });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    const check = page.getByRole("region", { name: "Conflict check" });
    await expect(check.getByText("2 lines conflict with platform rules")).toBeVisible();
    await check
      .getByRole("listitem")
      .filter({ hasText: "HEARTBEAT.md" })
      .getByRole("button", { name: "Dismiss" })
      .click();
    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();
    await expect(check.getByText("1 dismissed")).toBeVisible();
    await expect(check.getByRole("button", { name: "HEARTBEAT.md, line 3", exact: true })).not.toBeVisible();

    await check.getByRole("button", { name: "Show dismissed" }).click();
    const undone = page.waitForRequest((request) => request.method() === "DELETE");
    await check.getByRole("button", { name: "Undo" }).click();
    expect((await undone).url()).toContain(`/check/dismissals/${mockTemplateConflict.id}?source=published`);
    await expect(check.getByText("2 lines conflict with platform rules")).toBeVisible();
  });

  test("puts a suggested wording into the draft and keeps the other conflicts until the next save", async ({
    page,
  }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptUpdateDraft();
    const quote = mockTemplateConflict.quote;
    const suggestion = "If nothing changed, reply NO_REPLY.\nSay nothing else.";
    const memory = "Save what people tell you.";
    await data.platformTemplates.interceptGetDraft({
      body: {
        ...mockPlatformTemplateDraft,
        heartbeat_md: `${quote}\r\nBe kind.\r\n${quote}\r\nBe brief.`,
        soul_md: `# Soul\n${memory}`,
      },
    });
    const found = {
      ...mockTemplateCheck,
      conflicts: [
        {
          ...mockTemplateConflict,
          id: "memory",
          file: "SOUL.md",
          quote: memory,
          first_line: 2,
          last_line: 2,
          suggestion: `${memory.slice(0, -1)} when they ask.`,
        },
        {
          ...mockTemplateConflict,
          id: "memory-all",
          file: "SOUL.md",
          quote: memory,
          first_line: 2,
          last_line: 2,
          suggestion: `Only on request: ${memory}`,
        },
        { ...mockTemplateConflict, first_line: 1, last_line: 1, suggestion },
        { ...mockTemplateConflict, first_line: 3, last_line: 3, suggestion },
      ],
    };
    await data.platformTemplates.interceptCheck({ source: "published", answers: [found] });
    await data.platformTemplates.interceptCheck({ source: "draft", answers: [found, mockTemplateCheck] });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    const check = page.getByRole("region", { name: "Conflict check" });
    const first = check.getByRole("listitem").filter({ hasText: "HEARTBEAT.md, line 1" });
    await expect(first.getByText("Suggested wording")).toBeVisible();
    await expect(first.getByText("Say nothing else.")).toBeVisible();
    await expect(check.getByRole("button", { name: "Use this" })).toHaveCount(0);

    await page.getByRole("button", { name: /continue editing draft/i }).click();
    await first.getByRole("button", { name: "Use this" }).click();
    const heartbeat = page.getByRole("textbox", { name: "HEARTBEAT.md content" });
    await expect(heartbeat).toHaveValue(`${suggestion}\nBe kind.\n${quote}\nBe brief.`);
    const selected = await heartbeat.evaluate((element: HTMLTextAreaElement) =>
      element.value.slice(element.selectionStart, element.selectionEnd),
    );
    expect(selected).toBe(suggestion);
    await expect(check.getByText("From your last save. Save to check again.")).toBeVisible();
    await expect(check.getByText("3 lines conflict with platform rules")).toBeVisible();

    const second = check.getByRole("listitem").filter({ hasText: "HEARTBEAT.md, line 4" });
    await second.getByRole("button", { name: "Use this" }).click();
    await expect(heartbeat).toHaveValue(`${suggestion}\nBe kind.\n${suggestion}\nBe brief.`);
    await expect(check.getByText("2 lines conflict with platform rules")).toBeVisible();

    const onRequest = check.getByRole("listitem").filter({ hasText: "Only on request" });
    await onRequest.getByRole("button", { name: "Use this" }).click();
    await expect(page.getByLabel("SOUL.md content")).toHaveValue(`# Soul\nOnly on request: ${memory}`);
    await expect(onRequest).toHaveCount(0);
    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();

    const saved = page.waitForRequest((request) => request.method() === "PATCH");
    await page.getByRole("button", { name: /save draft/i }).click();
    expect((await saved).postDataJSON().soul_md).toBe(`# Soul\nOnly on request: ${memory}`);
    await expect(check.getByText("No conflicts found", { exact: true })).toBeVisible();
  });

  test("dismisses a conflict while other edits are unsaved", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptGetDraft({
      body: { ...mockPlatformTemplateDraft, heartbeat_md: mockTemplateConflict.quote },
    });
    await data.platformTemplates.interceptDismissals();
    await data.platformTemplates.interceptCheck({ source: "published" });
    await data.platformTemplates.interceptCheck({
      source: "draft",
      answers: [
        { ...mockTemplateCheck, conflicts: [mockTemplateConflict] },
        { ...mockTemplateCheck, conflicts: [{ ...mockTemplateConflict, dismissed: true }] },
        { ...mockTemplateCheck, conflicts: [mockTemplateConflict] },
      ],
    });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    await page.getByRole("button", { name: /continue editing draft/i }).click();
    const check = page.getByRole("region", { name: "Conflict check" });
    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();
    await page.getByLabel("SOUL.md content").fill("You review code and post a summary.");
    await check.getByRole("button", { name: "Dismiss" }).click();
    await expect(check.getByText("Save the draft to check it")).toBeVisible();

    await expect(check.getByText("1 dismissed")).toBeVisible();
    await check.getByRole("button", { name: "Show dismissed" }).click();
    await expect(
      check.getByRole("list", { name: "Dismissed conflicts" }).getByText(mockTemplateConflict.quote),
    ).toBeVisible();
    await check.getByRole("button", { name: "Undo" }).click();
    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();
    await expect(check.getByText("1 dismissed")).toHaveCount(0);
  });

  test("offers a suggestion only when it is certain which of two identical lines it is for", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetGlobalSkills();
    const quote = mockTemplateConflict.quote;
    const daily = (line: string) => `# Daily\n${line}\nKeep it short.`;
    const weekly = (line: string) => `# Weekly\n${line}\nAdd the numbers.`;
    const saved = `${daily(quote)}\n\n${weekly(quote)}`;
    await data.platformTemplates.interceptGetDraft({ body: { ...mockPlatformTemplateDraft, agents_md: saved } });
    const line = { ...mockTemplateConflict, file: "AGENTS.md" };
    const found = {
      ...mockTemplateCheck,
      conflicts: [
        { ...line, first_line: 2, last_line: 2, suggestion: "Daily wording." },
        { ...line, first_line: 6, last_line: 6, suggestion: "Weekly wording." },
      ],
    };
    await data.platformTemplates.interceptCheck({ source: "published" });
    await data.platformTemplates.interceptCheck({ source: "draft", answers: [found] });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    await page.getByRole("button", { name: /continue editing draft/i }).click();
    const check = page.getByRole("region", { name: "Conflict check" });
    const at = (number: number) => check.getByRole("listitem").filter({ hasText: `AGENTS.md, line ${number}` });
    const useThis = check.getByRole("button", { name: "Use this" });
    await at(2).getByRole("button", { name: "Use this" }).click();
    const agents = page.getByRole("textbox", { name: "AGENTS.md content" });
    await expect(agents).toHaveValue(`${daily("Daily wording.")}\n\n${weekly(quote)}`);
    await at(6).getByRole("button", { name: "Use this" }).click();
    await expect(agents).toHaveValue(`${daily("Daily wording.")}\n\n${weekly("Weekly wording.")}`);

    await agents.fill(weekly(quote));
    await expect(at(2)).toHaveCount(1);
    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();
    await expect(check.getByText("Suggested wording")).toHaveCount(0);
    await expect(useThis).toHaveCount(0);

    await agents.fill(`${weekly(quote)}\n\n${daily(quote)}`);
    await expect(check.getByText("2 lines conflict with platform rules")).toBeVisible();
    await expect(useThis).toHaveCount(0);

    await agents.fill(`Be kind.\n${saved}`);
    await expect(useThis).toHaveCount(2);
    await at(7).getByRole("button", { name: "Use this" }).click();
    await expect(agents).toHaveValue(`Be kind.\n${daily(quote)}\n\n${weekly("Weekly wording.")}`);
  });

  test("says that the first save of a new template sends its files to the model provider", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetGlobalSkills();

    await page.goto("/dashboard/platform/templates/new");
    await expect(page.getByRole("button", { name: "Save draft" })).toBeVisible();
    await expect(page.getByText("It sends the Template's files to the model provider.")).toBeVisible();
  });

  test("the publish dialog says that the check is loading and still lets you publish", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetDraft();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptCheck({ source: "published" });
    let answer = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    await page.route("**/api/v1/platform/templates/code-reviewer/check?source=draft", async (route) => {
      await answered;
      await route.fulfill({ json: { ...mockTemplateCheck, conflicts: [mockTemplateConflict] } });
    });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    await page.getByRole("button", { name: /continue editing draft/i }).click();
    await page.getByRole("button", { name: "Publish", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Publish platform template?" });
    await expect(dialog.getByText("Loading the conflict check…")).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Publish template" })).toBeEnabled();

    answer();
    await expect(dialog.getByText("1 line conflicts with a platform rule")).toBeVisible();
    await expect(dialog.getByText("Loading the conflict check…")).toHaveCount(0);
  });

  const soulConflict = { ...mockTemplateConflict, id: "conflict-soul", file: "SOUL.md", first_line: 1, last_line: 2 };
  const publishCases = [
    {
      name: "names the open conflicts",
      check: { ...mockTemplateCheck, conflicts: [{ ...mockTemplateConflict, dismissed: true }, soulConflict] },
      shown: ["1 line conflicts with a platform rule", "SOUL.md, line 1–2"],
    },
    {
      name: "says that the check is still running",
      check: { ...mockTemplateCheck, status: "RUNNING", finished_at: null },
      shown: ["The check hasn't finished."],
    },
    {
      name: "says that the check failed",
      check: { ...mockTemplateCheck, status: "FAILED", error_code: "model_error" },
      shown: ["This text hasn't been checked."],
    },
    {
      name: "says that nothing was checked",
      check: { ...mockTemplateCheck, status: "NOT_CHECKED", finished_at: null },
      shown: ["This text hasn't been checked."],
    },
    {
      name: "says that checks are not available",
      check: { ...mockTemplateCheck, status: "UNAVAILABLE", finished_at: null },
      shown: ["This text hasn't been checked."],
    },
    {
      name: "adds nothing when every conflict is dismissed",
      check: { ...mockTemplateCheck, conflicts: [{ ...mockTemplateConflict, dismissed: true }] },
      shown: [],
    },
    { name: "adds nothing when there are no conflicts", check: mockTemplateCheck, shown: [] },
  ];

  for (const { name, check, shown } of publishCases) {
    test(`the publish dialog ${name} and still publishes`, async ({ page }) => {
      const data = new DataSupport(page);
      await data.auth.interceptRefreshRequest();
      await data.users.interceptGetUserContextRequest();
      await data.users.interceptGetOrganizationsRequest();
      await data.platformTemplates.interceptGetLineages();
      await data.platformTemplates.interceptGetVersions();
      await data.platformTemplates.interceptGetDraft();
      await data.platformTemplates.interceptGetGlobalSkills();
      await data.platformTemplates.interceptPublishDraft();
      await data.platformTemplates.interceptCheck({ source: "published" });
      await data.platformTemplates.interceptCheck({ source: "draft", answers: [check] });

      await page.goto("/dashboard/platform/templates/code-reviewer");
      await page.getByRole("button", { name: /continue editing draft/i }).click();
      await page.getByRole("button", { name: "Publish", exact: true }).click();
      const dialog = page.getByRole("dialog", { name: "Publish platform template?" });
      await expect(dialog).toBeVisible();
      for (const text of shown) await expect(dialog.getByText(text, { exact: true })).toBeVisible();
      await expect(dialog.getByRole("region", { name: "Conflict check" })).toHaveCount(shown.length ? 1 : 0);
      await expect(dialog.getByText("HEARTBEAT.md")).toHaveCount(0);

      const published = page.waitForRequest((request) => request.url().endsWith("/draft/publish"));
      await dialog.getByRole("button", { name: "Publish template" }).click();
      await published;
    });
  }

  test("says so when a conflict could not be dismissed", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    await data.platformTemplates.interceptGetLineages();
    await data.platformTemplates.interceptGetVersions();
    await data.platformTemplates.interceptGetGlobalSkills();
    await data.platformTemplates.interceptDismissals({ status: 404 });
    await data.platformTemplates.interceptCheck({
      source: "published",
      answers: [{ ...mockTemplateCheck, conflicts: [mockTemplateConflict] }],
    });

    await page.goto("/dashboard/platform/templates/code-reviewer");
    const check = page.getByRole("region", { name: "Conflict check" });
    await check
      .getByRole("listitem")
      .filter({ hasText: "HEARTBEAT.md" })
      .getByRole("button", { name: "Dismiss" })
      .click();
    await expect(page.getByText("Conflict not found")).toBeVisible();
    await expect(check.getByText("1 line conflicts with a platform rule")).toBeVisible();
  });
});
