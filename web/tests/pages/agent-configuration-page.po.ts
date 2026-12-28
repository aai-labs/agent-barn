import { Locator, Page } from "@playwright/test";

export class AgentConfigurationPage {
  constructor(private page: Page) {}

  async goto(agentId: string, orgId: string) {
    await this.page.goto(`/dashboard/${orgId}/agents/${agentId}/configuration`);
  }

  integrationsSection(): Locator {
    return this.page.getByRole("region", { name: "Integrations", exact: true });
  }

  async addApolloCredential(key: string) {
    const section = this.integrationsSection();
    await section.getByRole("button", { name: "Edit", exact: true }).click();
    await section.getByRole("button", { name: "Apollo", exact: true }).click();
    await this.apolloKey().fill(key);
  }

  integrationCard(name: string): Locator {
    return this.integrationsSection()
      .locator("details")
      .filter({ has: this.page.locator("summary").getByText(name, { exact: true }) });
  }

  integrationKey(name: string): Locator {
    return this.integrationCard(name)
      .locator("label")
      .filter({ hasText: /^API key$/ })
      .locator("..")
      .locator("input");
  }

  apolloKey(): Locator {
    return this.integrationKey("Apollo");
  }

  async addFirecrawlCredential(key: string) {
    await this.integrationsSection().getByRole("button", { name: "Edit", exact: true }).click();
    await this.integrationsSection().getByRole("button", { name: "Firecrawl", exact: true }).click();
    await this.integrationKey("Firecrawl").fill(key);
  }

  async appendApolloCredential(key: string) {
    await this.integrationsSection().getByRole("button", { name: "Apollo", exact: true }).click();
    await this.apolloKey().fill(key);
  }

  async applyIntegrations() {
    await this.integrationsSection()
      .getByRole("button", { name: /^Apply(?: & Restart)?$/ })
      .click();
    await this.applyConfirmationButton().click();
  }

  async removeIntegration(name: string) {
    await this.integrationCard(name)
      .getByRole("button", { name: `Remove ${name}`, exact: true })
      .click();
  }

  profileHeading(): Locator {
    return this.page.getByRole("heading", { name: "Profile", exact: true });
  }

  /** A settings section in the navigation panel beside the page. */
  sectionLink(name: string): Locator {
    return this.page.getByRole("complementary").getByRole("link", { name, exact: true });
  }

  startDraftButton(): Locator {
    return this.page.getByRole("button", { name: /create override|start override draft/i });
  }

  draftHeading(): Locator {
    return this.page.getByRole("heading", { name: "Override Draft" });
  }

  artifact(name: string): Locator {
    return this.page.getByRole("textbox", { name: `${name} content` });
  }

  saveDraftButton(): Locator {
    return this.page.getByRole("button", { name: /save draft/i });
  }

  publishButton(): Locator {
    return this.page.getByRole("button", { name: /^publish$/i });
  }

  publishConfirmButton(): Locator {
    return this.page.getByRole("button", { name: /publish override/i });
  }

  versionSelect(): Locator {
    return this.page.getByRole("combobox", { name: "Template version" });
  }

  applyButton(): Locator {
    return this.page.getByRole("button", { name: /^Apply(?: & Restart)?$/i });
  }

  applyConfirmationButton(): Locator {
    return this.page.getByRole("dialog").getByRole("button", { name: /^Apply(?: & Restart)?$/i });
  }

  captureRestorePointButton(): Locator {
    return this.page.getByRole("button", { name: /capture restore point/i });
  }

  captureAction(): Locator {
    return this.page.getByTestId("capture-action");
  }

  restorePointRows(): Locator {
    return this.page.getByTestId("restore-point-row");
  }

  restorePointRow(label: string): Locator {
    return this.restorePointRows().filter({ hasText: label });
  }

  restoreButton(): Locator {
    return this.page.getByRole("button", { name: /^Restore$/ });
  }

  restoreConfirmNameInput(): Locator {
    return this.page.getByRole("dialog").getByLabel(/type .* to confirm/i);
  }

  restoreConfirmButton(): Locator {
    return this.page.getByRole("dialog").getByRole("button", { name: /restore agent/i });
  }

  reapplyConfigurationCheckbox(): Locator {
    return this.page.getByRole("checkbox", {
      name: /also re-apply the recorded configuration/i,
    });
  }

  spendLimitSection(): Locator {
    return this.page.getByRole("region", { name: "Model spend limit" });
  }

  editSpendLimitButton(): Locator {
    return this.spendLimitSection().getByRole("button", { name: "Edit" });
  }

  /** Empty means "follow the default"; this is the explicit way back to it. */
  useDefaultSpendLimitButton(): Locator {
    return this.spendLimitSection().getByRole("button", { name: "Use the default" });
  }

  agentSpendLimitInput(): Locator {
    return this.page.getByLabel("Agent limit (US dollars)", { exact: true });
  }

  saveSpendLimitButton(): Locator {
    return this.spendLimitSection().getByRole("button", { name: "Save limit" });
  }

  confirmSpendLimitButton(): Locator {
    return this.page.getByRole("dialog").getByRole("button", { name: "Save limit" });
  }
}
