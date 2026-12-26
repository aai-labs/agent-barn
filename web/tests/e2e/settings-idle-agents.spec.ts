import { expect, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";
import { SettingsIdleAgentsPage } from "../pages/settings-idle-agents.po";

test.describe("Settings · Idle Agents", () => {
  test.describe.configure({ mode: "serial" });

  let dataSupport: DataSupport;
  let idle: SettingsIdleAgentsPage;

  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    dataSupport = new DataSupport(page);
    idle = new SettingsIdleAgentsPage(page);

    await dataSupport.auth.interceptRefreshRequest();
    await dataSupport.users.interceptGetUserContextRequest();
    await dataSupport.users.interceptGetOrganizationsRequest();
    await dataSupport.organizations.interceptGetOrganization();
    await dataSupport.organizations.interceptAgentSettings();
  });

  test("reports the platform policy until the organization chooses its own", async () => {
    await idle.open();

    await expect(idle.card.getByText("Stopped after 7 days unused")).toBeVisible();
    await expect(idle.card.getByText("The platform", { exact: true })).toBeVisible();
  });

  test("a shorter window is confirmed, sent alone and becomes the organization's own", async ({ page }) => {
    await idle.open();
    await idle.edit();
    await idle.days.fill("1");
    const request = page.waitForRequest((r) => r.url().endsWith("/agent-settings") && r.method() === "PUT");
    await idle.save();

    // The confirmation has to say a stopped Agent does not wake up on its own.
    await expect(idle.dialog.getByText(/for 1 day is stopped/)).toBeVisible();
    await expect(idle.dialog.getByText(/go unanswered until someone starts it/)).toBeVisible();
    await idle.confirm();

    expect((await request).postDataJSON()).toEqual({ idle_autostop_days: 1 });
    await expect(idle.card.getByText("Stopped after 1 day unused")).toBeVisible();
    await expect(idle.card.getByText("This organization", { exact: true })).toBeVisible();
  });

  test("turning it off keeps idle Agents running, where the platform leaves it to the organization", async () => {
    await dataSupport.organizations.interceptAgentSettings({
      settings: { platform_idle_autostop_enabled: false, idle_autostop_enabled: true },
    });
    await idle.open();
    await idle.edit();
    await idle.stopIdleAgents.click();
    await expect(idle.days).toBeDisabled();
    await idle.save();
    await idle.confirm();

    await expect(idle.card.getByText("Kept running")).toBeVisible();
  });

  test("a window past 90 days is refused before it is sent, where the platform sets no ceiling", async () => {
    await dataSupport.organizations.interceptAgentSettings({ settings: { platform_idle_autostop_enabled: false } });
    await idle.open();
    await idle.edit();
    await idle.days.fill("91");

    await expect(idle.card.getByText(/whole number of days from 1 to 90/)).toBeVisible();
    await expect(idle.card.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  test("while the platform stops idle Agents, it can't be turned off or set past the platform's days", async () => {
    await dataSupport.organizations.interceptAgentSettings({
      settings: { platform_idle_autostop_days: 5, effective_idle_autostop_days: 5 },
    });
    await idle.open();
    await idle.edit();

    await expect(idle.stopIdleAgents).toBeChecked();
    await expect(idle.stopIdleAgents).toBeDisabled();
    await expect(idle.card.getByText(/after 5 days at most/)).toBeVisible();
    await idle.days.fill("6");
    await expect(idle.card.getByText(/whole number of days from 1 to 5/)).toBeVisible();
    await expect(idle.card.getByRole("button", { name: "Save" })).toBeDisabled();

    await idle.days.fill("3");
    await idle.save();
    await idle.confirm();
    await expect(idle.card.getByText("Stopped after 3 days unused")).toBeVisible();
  });

  test("clearing the organization's window confirms the platform's, which it then follows", async () => {
    await dataSupport.organizations.interceptAgentSettings({
      settings: { idle_autostop_days: 3, effective_idle_autostop_days: 3 },
    });
    await idle.open();
    await idle.edit();
    await idle.days.fill("");
    await idle.save();

    await expect(idle.dialog.getByText(/for 7 days is stopped/)).toBeVisible();
    await idle.confirm();
    await expect(idle.card.getByText("Stopped after 7 days unused")).toBeVisible();
    await expect(idle.card.getByText("The platform", { exact: true })).toBeVisible();
  });
});
