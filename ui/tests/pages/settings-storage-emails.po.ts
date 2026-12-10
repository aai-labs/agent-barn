import { Page, expect } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";

/** Locators and user actions for Settings → Agents → Storage emails. Assertions live in the spec. */
export class SettingsStorageEmailsPage {
  constructor(private page: Page) {}

  get card() {
    return this.page.getByRole("region", { name: "Storage emails" });
  }

  get emailOwnersAndAdmins() {
    return this.page.getByRole("checkbox", { name: "Email owners and admins when an Agent's storage is close to full" });
  }

  async open() {
    await this.page.goto(`/dashboard/${TEST_ORG_ID}/settings?tab=agents`);
    await expect(this.card).toBeVisible();
  }

  async edit() {
    await this.card.getByRole("button", { name: "Edit" }).click();
  }

  /** Opens the confirmation dialog. */
  async save() {
    await this.card.getByRole("button", { name: "Save" }).click();
  }

  get dialog() {
    return this.page.getByRole("dialog");
  }

  /** Confirms it, which is what actually saves. */
  async confirm() {
    await this.dialog.getByRole("button", { name: "Save" }).click();
  }
}
