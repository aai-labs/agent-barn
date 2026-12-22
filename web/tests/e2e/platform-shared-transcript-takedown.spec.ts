import { expect, test, type Page } from "@playwright/test";

import UserContext from "../fixtures/user-context.json";
import { DataSupport } from "../pages/data-support/data-support.po";

test.use({ storageState: { cookies: [], origins: [] } });

const LINK = "https://agents.example.com/s/takedownToken_0123456789abcdefghijklmnopq";
const TAKEN_DOWN = {
  title: "How do I rotate my API key?",
  agent_name: "Ella",
  organization_name: "Acme",
  already_revoked: false,
};

async function platformAdmin(page: Page) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext: { ...UserContext, is_platform_admin: true } });
  await data.users.interceptGetOrganizationsRequest();
  const takedowns: unknown[] = [];
  return {
    takedowns,
    respond: (status: number, body: unknown) =>
      page.route("**/api/v1/platform/shared-transcripts/takedowns", async (route) => {
        takedowns.push(route.request().postDataJSON());
        await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
      }),
  };
}

async function openSection(page: Page) {
  await page.goto("/dashboard/platform/settings?section=shared-chats");
}

test("a Platform Administrator takes a Share Link down after confirming", async ({ page }) => {
  const admin = await platformAdmin(page);
  await admin.respond(200, TAKEN_DOWN);
  await openSection(page);

  await page.getByLabel("Share Link").fill(`  ${LINK}  `);
  await page.getByRole("button", { name: "Take down" }).click();

  const confirm = page.getByRole("dialog");
  await expect(confirm).toContainText("This can't be undone");
  expect(admin.takedowns).toEqual([]);
  await confirm.getByRole("button", { name: "Take down link" }).click();

  await expect(page.getByRole("status")).toContainText(
    "Taken down: “How do I rotate my API key?” from Ella in Acme.",
  );
  expect(admin.takedowns).toEqual([{ link: LINK }]);
  await expect(page.getByLabel("Share Link")).toHaveValue("");
});

test("a link that was already revoked says so", async ({ page }) => {
  const admin = await platformAdmin(page);
  await admin.respond(200, { ...TAKEN_DOWN, already_revoked: true });
  await openSection(page);

  await page.getByLabel("Share Link").fill(LINK);
  await page.getByRole("button", { name: "Take down" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Take down link" }).click();

  await expect(page.getByRole("status")).toContainText("was already revoked. It is taken down now, so it can't be restored.");
});

test("an unknown link shows the API's reason and keeps what was pasted", async ({ page }) => {
  const admin = await platformAdmin(page);
  await admin.respond(404, { detail: "No Shared Transcript has that link." });
  await openSection(page);

  await page.getByLabel("Share Link").fill(LINK);
  await page.getByRole("button", { name: "Take down" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Take down link" }).click();

  const form = page.getByRole("form", { name: "Take down a shared chat" });
  await expect(form.getByRole("alert")).toHaveText("No Shared Transcript has that link.");
  await expect(page.getByLabel("Share Link")).toHaveValue(LINK);
});
