import { Locator, Page, Request } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";

export class AgentDetailPage {
  constructor(private page: Page) {}

  async goto(agentId = "33333333-3333-4333-8333-333333333333") {
    await this.page.goto(`/dashboard/${TEST_ORG_ID}/agents/${agentId}`);
  }

  /**
   * Opens an Agent's address without reloading, as an in-app link or the back button would,
   * so what the page has cached survives the move.
   */
  async gotoWithinApp(organizationId: string, agentId: string) {
    await this.page.evaluate((path) => {
      window.history.pushState(window.history.state, "", path);
      window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
    }, `/dashboard/${organizationId}/agents/${agentId}`);
  }

  /** The Agent's Chat; an Agent opens on its Overview. */
  async gotoChat(agentId = "33333333-3333-4333-8333-333333333333") {
    await this.page.goto(`/dashboard/${TEST_ORG_ID}/agents/${agentId}?tab=chat`);
  }

  /** Chooses files with the Chat composer's paperclip. */
  async attachChatFiles(files: { name: string; mimeType: string; buffer: Buffer }[]) {
    const chooser = this.page.waitForEvent("filechooser");
    await this.page.getByRole("button", { name: "Attach files" }).click();
    await (await chooser).setFiles(files);
  }

  chatComposer(): Locator {
    return this.page.getByPlaceholder("Send a message...");
  }

  /** The chat list a phone opens from the Chat tab's header. */
  chatListSheet(): Locator {
    return this.page.getByRole("dialog", { name: "Chats" });
  }

  async openChatListSheet() {
    await this.page.getByRole("button", { name: "Chats", exact: true }).click();
  }

  /** The rail beside the open chat with one tick per message the viewer sent. */
  promptNavigator(): Locator {
    return this.page.getByRole("navigation", { name: "Your messages" });
  }

  promptTick(preview: string): Locator {
    return this.promptNavigator().getByRole("button", { name: `Go to your message: ${preview}`, exact: true });
  }

  /** A message in the open chat, sent or received, by part of its text. */
  chatMessage(text: string): Locator {
    return this.page.locator("[data-message-id]").filter({ hasText: text });
  }

  async goToPrompt(preview: string) {
    await this.promptTick(preview).click();
  }

  async openFocusedActivity(agentId: string) {
    await this.page.goto(
      `/dashboard/${TEST_ORG_ID}/agents/${agentId}?tab=activity` +
        "&from=2026-09-10T00:00:00Z&to=2026-09-13T00:00:00Z" +
        "&focusFrom=2026-09-12T11:29:00Z&focusTo=2026-09-12T11:30:00Z",
    );
  }

  async clearActivityDates() {
    await this.page.getByRole("button", { name: "Date range", exact: true }).click();
    await this.page.getByRole("button", { name: "Clear dates", exact: true }).click();
  }

  runtimeDiagnostics(): Locator {
    return this.page.getByTestId("agent-runtime-diagnostics");
  }

  /** The Agent's name: its step in the desktop path bar, or the page heading on a phone. */
  agentName(name: string): Locator {
    return this.page
      .getByRole("button", { name: `Switch agent. Current: ${name}` })
      .or(this.page.getByRole("heading", { name, level: 1 }));
  }

  /** The path bar's chip with the Agent's status, runtime and model. */
  runtimeChip(): Locator {
    return this.page.getByTestId("agent-runtime-chip");
  }

  /** A section link in the navigation panel beside the page. */
  sectionLink(name: string): Locator {
    return this.page.getByRole("complementary").getByRole("link", { name, exact: true });
  }

  async openSection(name: string) {
    await this.sectionLink(name).click();
  }

  /**
   * Opens a section of the Agent's settings. The panel link changes the URL, so this
   * waits for the section's own heading before anything acts on the section.
   */
  async openConfigurationSection(name: string) {
    await this.sectionLink(name).click();
    await this.page.getByRole("heading", { name, level: 2, exact: true }).waitFor();
  }

  configureButton(): Locator {
    return this.sectionLink("Agent settings");
  }

  configDrawerHeading(): Locator {
    return this.page.getByRole("heading", { name: "Configuration", exact: true });
  }

  editButton(): Locator {
    return this.page.getByRole("button", { name: "Edit", exact: true });
  }

  hireButton(): Locator {
    return this.page.getByRole("button", { name: /hire agent/i });
  }

  costsTab(): Locator {
    return this.sectionLink("Costs");
  }

  async openCostsTab() {
    await this.costsTab().click();
  }

  resourceUsageTab(): Locator {
    return this.sectionLink("Resource usage");
  }

  async gotoResourceUsage(agentId = "33333333-3333-4333-8333-333333333333", range?: string) {
    const query = range ? `&range=${range}` : "";
    await this.page.goto(`/dashboard/${TEST_ORG_ID}/agents/${agentId}?tab=resource-usage${query}`);
  }

  /** The labels of the Agent's sections in the navigation panel, in the order they are drawn. */
  tabLabels(): Promise<string[]> {
    return this.page.getByRole("complementary").getByRole("navigation").getByRole("link").allTextContents();
  }

  toolCallsTab(): Locator {
    return this.sectionLink("Tool calls");
  }

  toolCallRow(toolName: string): Locator {
    return this.page.getByRole("row").filter({ hasText: toolName });
  }

  toolCallDetailsToggle(toolName: string): Locator {
    return this.page.getByRole("button", { name: `Details for ${toolName}` });
  }

  channelsTab(): Locator {
    return this.sectionLink("Messaging");
  }

  connectionDetailsLink(): Locator {
    return this.page.getByRole("link", { name: "View details", exact: true });
  }

  connectionIdentity(identity: string): Locator {
    return this.page.getByText(`Connected as ${identity}`, { exact: true });
  }

  connectionProviderStatus(status: string): Locator {
    return this.page.getByText(status, { exact: true });
  }

  lifecycleMenu(): Locator {
    return this.page.getByTestId("agent-lifecycle-menu");
  }

  /** The desktop path bar's "Update available" button. */
  updateNotice(): Locator {
    return this.page.getByTestId("agent-update-notice");
  }

  /** The details the notice opens: the explanation, release notes and Update. */
  updateNoticeDetails(): Locator {
    return this.page.getByRole("dialog");
  }

  updateBanner(): Locator {
    return this.page.getByTestId("agent-update-banner");
  }

  updateButton(): Locator {
    return this.page.getByTestId("agent-update-button");
  }

  pendingModelBanner(): Locator {
    return this.page.getByTestId("agent-pending-model-banner");
  }

  pendingModelRestartButton(): Locator {
    return this.page.getByTestId("agent-pending-model-restart");
  }

  agentsMdLimitBanner(): Locator {
    return this.page.getByTestId("agent-agents-md-limit-banner");
  }

  agentsMdLimitTemplateLink(): Locator {
    return this.page.getByTestId("agent-agents-md-limit-template-link");
  }

  updateOutcome(): Locator {
    return this.page.getByTestId("agent-update-outcome");
  }

  updateSkipBackupButton(): Locator {
    return this.page.getByTestId("agent-update-skip-backup-button");
  }

  updateReleasesLink(): Locator {
    return this.page.getByTestId("agent-update-releases-link");
  }

  lifecycleMenuTrigger(): Locator {
    return this.page.getByRole("button", { name: "More lifecycle actions" });
  }

  provisioningErrorBanner(): Locator {
    return this.page.getByTestId("agent-error-banner");
  }

  provisioningErrorDetail(): Locator {
    return this.page.getByTestId("agent-error-detail");
  }

  providerErrorAlert(): Locator {
    return this.page.getByRole("alert").filter({ hasText: "Latest provider error" });
  }

  providerErrorMessage(): Locator {
    return this.providerErrorAlert().locator("p");
  }

  addConnectionButton(): Locator {
    return this.page.getByRole("button", { name: "Add connection", exact: true });
  }

  selectPlatformButton(platformName: string): Locator {
    return this.page.getByRole("button", { name: `Select ${platformName}`, exact: true });
  }

  setupHint(text: string | RegExp): Locator {
    return this.page.getByText(text);
  }

  editConnectionButton(connectionName: string): Locator {
    return this.page.getByRole("button", { name: `Edit ${connectionName}`, exact: true });
  }

  getInstallLinkButton(): Locator {
    return this.page.getByRole("button", { name: "Get install link", exact: true });
  }

  installBotServerLink(): Locator {
    return this.page.getByRole("link", { name: "Install bot to server" });
  }

  connectionNameInput(): Locator {
    return this.page.getByLabel("Connection name", { exact: true });
  }

  connectionSettingsInput(label: string): Locator {
    return this.page.getByLabel(label, { exact: true });
  }

  removeArraySettingChip(label: string): Locator {
    // Array settings render committed values as chips named after the directory
    // label they display (falling back to the raw platform ID when unknown).
    return this.page.getByRole("button", { name: `Remove ${label}`, exact: true });
  }

  saveConnectionButton(): Locator {
    return this.page.getByRole("button", { name: "Save changes", exact: true });
  }

  credentialInput(label: string): Locator {
    // The visibility toggle contributes its accessible name to the wrapped
    // textbox, so use the stable field label as a partial accessible-name match.
    return this.page.getByRole("textbox", { name: label });
  }

  credentialVisibilityButton(label: string, visible: boolean): Locator {
    return this.page.getByRole("button", { name: `${visible ? "Hide" : "Show"} ${label}`, exact: true });
  }

  browseDirectoryButton(fieldLabel: string): Locator {
    return this.page.getByRole("button", { name: `Browse ${fieldLabel}`, exact: true });
  }

  defaultDeliveryToggle(): Locator {
    return this.page.getByRole("checkbox", { name: "Send scheduled results through this Connection" });
  }

  defaultDestinationBrowse(): Locator {
    return this.page.getByRole("button", { name: "Browse Default channel or recipient" });
  }

  defaultDestinationInput(): Locator {
    return this.page.getByLabel("Default channel or recipient", { exact: true });
  }

  /** The chosen destination renders as a removable chip, replacing the input. */
  defaultDestinationChip(name: string | RegExp): Locator {
    return this.page.getByRole("button", { name: new RegExp(`^Remove ${name}$`) });
  }

  defaultDestinationTypeOptions(): Locator {
    return this.page.getByRole("option");
  }

  directoryPicker(): Locator {
    return this.page.getByRole("dialog");
  }

  directoryPickerSearch(placeholder: string): Locator {
    return this.directoryPicker().getByRole("combobox", { name: placeholder });
  }

  directoryPickerOption(name: string | RegExp): Locator {
    return this.directoryPicker().getByRole("option", { name });
  }

  directoryPickerConfirmButton(): Locator {
    return this.directoryPicker().getByRole("button", { name: "OK", exact: true });
  }

  connectPlatformButton(platformName: string): Locator {
    return this.page.getByRole("button", { name: `Connect ${platformName}`, exact: true });
  }

  waitForConnectionMutation(method: "PATCH" | "POST"): Promise<Request> {
    return this.page.waitForRequest((request) => request.method() === method && request.url().includes("/connections"));
  }

  groupPolicySelect(): Locator {
    return this.page.getByLabel(/channel access/i);
  }

  dmPolicySelect(): Locator {
    return this.page.getByLabel(/direct messages/i);
  }

  channelSearchInput(): Locator {
    return this.page.getByPlaceholder(/search channels|loading channels/i);
  }

  skillsTab(): Locator {
    return this.sectionLink("Skills");
  }

  skillsSearchInput(): Locator {
    return this.page.getByPlaceholder("Search skills…");
  }

  addSkillButton(): Locator {
    return this.page.getByRole("button", { name: "Add" });
  }

  removeSkillButton(): Locator {
    return this.page.getByRole("button", { name: "Remove" });
  }

  confirmRemoveSkillButton(): Locator {
    return this.page.getByRole("dialog").getByRole("button", { name: "Remove skill", exact: true });
  }

  undoSkillButton(): Locator {
    return this.page.getByRole("button", { name: "Undo" });
  }

  cancelSkillButton(): Locator {
    return this.page
      .getByText("· Adding", { exact: true })
      .locator("../..")
      .getByRole("button", { name: "Cancel", exact: true });
  }

  saveSkillsButton(): Locator {
    return this.page
      .locator('section[aria-label="Skills"] footer')
      .getByRole("button", { name: /^Apply(?: & Restart)?$/i });
  }

  keysTab(): Locator {
    return this.page.getByRole("complementary").getByRole("link", { name: "Integrations", exact: true });
  }

  appTokenInput(): Locator {
    return this.page.getByPlaceholder(/xapp-/);
  }

  botTokenInput(): Locator {
    return this.page.getByPlaceholder(/xoxb-/);
  }

  saveTokensButton(): Locator {
    return this.page
      .locator('section[aria-label="Integrations"] footer')
      .getByRole("button", { name: /^Apply(?: & Restart)?$/i });
  }

  saveIntegrationsButton(): Locator {
    return this.saveTokensButton();
  }

  applyAndRestartConfirmationButton(): Locator {
    return this.page.getByRole("dialog").getByRole("button", { name: /^Apply(?: & Restart)?$/i });
  }

  removeCredentialButton(): Locator {
    return this.page.getByRole("button", { name: "Remove GitHub", exact: true });
  }

  shareButton(): Locator {
    return this.page.getByRole("button", { name: /^share$/i });
  }

  shareDialog(): Locator {
    return this.page.getByRole("dialog");
  }

  generalAccessSelect(): Locator {
    return this.shareDialog().getByLabel("General access", { exact: true });
  }

  generalAccessRoleSelect(): Locator {
    return this.shareDialog().getByLabel(/general access role/i);
  }

  memberRoleSelect(email: string): Locator {
    return this.shareDialog().getByLabel(`Access role for ${email}`);
  }

  async removeMember(email: string) {
    await this.memberRoleSelect(email).selectOption({ label: "Remove access" });
  }

  shareSearchInput(): Locator {
    return this.shareDialog().getByPlaceholder(/search members/i);
  }

  addCandidateButton(email: string): Locator {
    return this.shareDialog().getByRole("button", { name: `Add ${email}` });
  }

  saveShareButton(): Locator {
    return this.shareDialog().getByRole("button", { name: /^save$/i });
  }

  cancelShareButton(): Locator {
    return this.shareDialog().getByRole("button", { name: /^cancel$/i });
  }

  shareHelpButton(): Locator {
    return this.shareDialog().getByRole("button", {
      name: /what can each agent access role do/i,
    });
  }

  shareHelpDialog(): Locator {
    return this.page.getByRole("dialog", { name: /agent access roles/i });
  }
}
