import type { Locator, Page } from "@playwright/test";

/** Locators and user actions for Platform → Agents. Assertions live in the spec. */
export class PlatformAgentsPage {
  constructor(private page: Page) {}

  async goto() {
    await this.page.goto("/dashboard/platform/agents");
  }

  heading(): Locator {
    return this.page.getByRole("heading", { name: "Agents", level: 1 });
  }

  /** One Organization's group, named by the Organization. */
  organization(name: string): Locator {
    return this.page.getByRole("region", { name, exact: true });
  }

  row(agentId: string): Locator {
    return this.page.getByTestId(`platform-agent-row-${agentId}`);
  }

  async search(text: string) {
    await this.page.getByPlaceholder("Search by agent, bot or organization").fill(text);
  }

  async openOverride(agentName: string) {
    await this.openOverrideMenu(agentName);
    await this.page.getByRole("menuitem", { name: "CPU & memory" }).click();
  }

  async openStorageOverride(agentName: string) {
    await this.openOverrideMenu(agentName);
    await this.page.getByRole("menuitem", { name: "Storage" }).click();
  }

  private async openOverrideMenu(agentName: string) {
    await this.page.getByRole("button", { name: `Override ${agentName}`, exact: true }).click();
  }

  dialog(): Locator {
    return this.page.getByTestId("override-agent-size-dialog");
  }

  async chooseSize(label: string) {
    await this.dialog().getByRole("combobox", { name: "Size" }).click();
    await this.page.getByRole("option", { name: label }).click();
  }

  async setSize() {
    await this.dialog().getByRole("button", { name: "Set size" }).click();
  }

  async clearOverride() {
    await this.dialog().getByRole("button", { name: "Clear override" }).click();
  }
}
