import { Locator, Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";

/** Locators and user actions for the Organization's Unusual activity page. */
export class OrganizationAnomaliesPage {
  constructor(private page: Page) {}

  async goto(orgId = TEST_ORG_ID) {
    await this.page.goto(`/dashboard/${orgId}/unusual-activity`);
  }

  /** The page's entry in the navigation rail. */
  navLink(): Locator {
    return this.page.getByRole("navigation").getByRole("link", { name: "Unusual activity", exact: true });
  }

  anomalies(): Locator {
    return this.page.getByTestId("anomaly");
  }

  async filter(label: string, option: string) {
    await this.page.getByRole("combobox", { name: label }).click();
    await this.page.getByRole("option", { name: option, exact: true }).click();
  }
}
