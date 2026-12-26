import type { Locator, Page } from "@playwright/test";

/** Locators and user actions for Platform → Usage. Assertions live in the spec. */
export class PlatformUsagePage {
  constructor(private page: Page) {}

  async goto(query = "") {
    await this.page.goto(`/dashboard/platform/usage${query}`);
  }

  heading(): Locator {
    return this.page.getByRole("heading", { name: "Usage", level: 1 });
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

  ownersHeading(): Locator {
    return this.page.getByRole("heading", { name: "Users: spend of owned organizations" });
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

  railLink(name: string): Locator {
    return this.page.getByRole("navigation", { name: "Main" }).getByRole("link", { name, exact: true });
  }
}
