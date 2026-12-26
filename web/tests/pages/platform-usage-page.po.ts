import type { Locator, Page } from "@playwright/test";

/** Locators and user actions for Platform → Usage. Assertions live in the spec. */
export class PlatformUsagePage {
  constructor(private page: Page) {}

  async goto(query = "") {
    await this.page.goto(`/dashboard/platform/usage${query}`);
  }

  async gotoOrganizations(query = "") {
    await this.page.goto(`/dashboard/platform/usage/organizations${query}`);
  }

  async gotoUsers(query = "") {
    await this.page.goto(`/dashboard/platform/usage/users${query}`);
  }

  heading(name = "Usage"): Locator {
    return this.page.getByRole("heading", { name, level: 1 });
  }

  monthlyChart(): Locator {
    return this.page.getByTestId("usage-monthly-chart");
  }

  monthlyTableRows(): Locator {
    return this.page.getByTestId("usage-monthly-table").locator("tbody tr");
  }

  async showMonthlyTable() {
    await this.page.getByRole("button", { name: "Show table" }).click();
  }

  topOrganizations(): Locator {
    return this.page.getByTestId("usage-top-organizations").getByRole("listitem");
  }

  lowCredit(): Locator {
    return this.page.getByTestId("usage-low-credit").getByRole("listitem");
  }

  panelLink(name: string): Locator {
    return this.page.getByRole("link", { name, exact: true });
  }

  total(testId: string): Locator {
    return this.page.getByTestId(testId);
  }

  organizationRows(): Locator {
    return this.page.getByTestId("usage-organizations-table").locator("tbody tr");
  }

  ownerRows(): Locator {
    return this.page.getByTestId("usage-owners-table").locator("tbody tr");
  }

  unattributed(): Locator {
    return this.page.getByTestId("usage-unattributed");
  }

  async sortOrganizationsBy(column: string) {
    await this.page.getByTestId("usage-organizations-table").getByRole("button", { name: column, exact: true }).click();
  }

  async exportOrganizations() {
    const section = this.page.getByRole("region", { name: "Organizations", exact: true });
    const download = this.page.waitForEvent("download");
    await section.getByRole("button", { name: "Export CSV" }).click();
    return download;
  }

  async choosePeriod(label: string) {
    await this.page.getByRole("combobox", { name: "Period" }).click();
    await this.page.getByRole("option", { name: label }).click();
  }

  async searchOrganizations(text: string) {
    await this.page.getByRole("textbox", { name: "Search organizations or owners" }).fill(text);
  }

  async searchUsers(text: string) {
    await this.page.getByRole("textbox", { name: "Search users or their organizations" }).fill(text);
  }

  async chooseBilling(label: string) {
    await this.page.getByRole("combobox", { name: "Billing" }).click();
    await this.page.getByRole("option", { name: label }).click();
  }

  async onlyOrganizationsThatSpent() {
    await this.page
      .getByRole("region", { name: "Organizations", exact: true })
      .getByLabel("Spent in period only")
      .check();
  }

  organizationsFooter(): Locator {
    return this.page.getByTestId("usage-organizations-table").locator("tfoot");
  }

  ownersFooter(): Locator {
    return this.page.getByTestId("usage-owners-table").locator("tfoot");
  }

  railLink(name: string): Locator {
    return this.page.getByRole("navigation", { name: "Main" }).getByRole("link", { name, exact: true });
  }
}
