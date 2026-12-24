import { Page, expect } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";

/** Locators and user actions for Settings → Idle Agents. Assertions live in the spec. */
export class SettingsIdleAgentsPage {
  constructor(private page: Page) {}

  get heading() {
    return this.page.getByRole("heading", { name: "Idle Agents", exact: true });
  }

  get card() {
    return this.page.getByRole("region", { name: "Idle Agents" });
  }

  get dialog() {
    return this.page.getByRole("dialog");
  }

  get stopIdleAgents() {
    return this.page.getByRole("checkbox", { name: "Stop Agents nobody is using" });
  }

  get days() {
    return this.page.getByLabel("Stop after (days)", { exact: true });
  }

  async open() {
    await this.page.goto(`/dashboard/${TEST_ORG_ID}/settings?tab=idle-agents`);
    await expect(this.heading).toBeVisible();
  }

  async edit() {
    await this.card.getByRole("button", { name: "Edit" }).click();
  }

  /** Opens the confirmation dialog. */
  async save() {
    await this.card.getByRole("button", { name: "Save" }).click();
  }

  /** Confirms it, which is what actually saves. */
  async confirm() {
    await this.dialog.getByRole("button", { name: "Save" }).click();
  }
}
