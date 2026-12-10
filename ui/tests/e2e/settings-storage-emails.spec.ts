import { expect, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";
import { SettingsStorageEmailsPage } from "../pages/settings-storage-emails.po";

test.describe("Settings · Storage emails", () => {
  let dataSupport: DataSupport;
  let storageEmails: SettingsStorageEmailsPage;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    dataSupport = new DataSupport(page);
    storageEmails = new SettingsStorageEmailsPage(page);

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.organizations.interceptGetOrganization();
    await dataSupport.organizations.interceptAgentSettings();
  });

  test("storage emails are on until the organization turns them off", async ({ page }) => {
    await storageEmails.open();
    await expect(storageEmails.card.getByText("On", { exact: true })).toBeVisible();

    await storageEmails.edit();
    await expect(storageEmails.emailOwnersAndAdmins).toBeChecked();
    await storageEmails.emailOwnersAndAdmins.click();
    const request = page.waitForRequest((r) => r.url().endsWith("/agent-settings") && r.method() === "PUT");
    await storageEmails.save();
    await expect(storageEmails.dialog.getByText(/no longer emailed/)).toBeVisible();
    await storageEmails.confirm();

    expect((await request).postDataJSON()).toEqual({ volume_alerts_enabled: false });
    await expect(storageEmails.card.getByText("Off", { exact: true })).toBeVisible();
  });

  test("turning them back on sends only that", async ({ page }) => {
    await dataSupport.organizations.interceptAgentSettings({
      settings: { volume_alerts_enabled: false, effective_volume_alerts_enabled: false },
    });
    await storageEmails.open();
    await storageEmails.edit();
    await storageEmails.emailOwnersAndAdmins.click();
    const request = page.waitForRequest((r) => r.url().endsWith("/agent-settings") && r.method() === "PUT");
    await storageEmails.save();
    await storageEmails.confirm();

    expect((await request).postDataJSON()).toEqual({ volume_alerts_enabled: true });
    await expect(storageEmails.card.getByText("On", { exact: true })).toBeVisible();
  });
});
