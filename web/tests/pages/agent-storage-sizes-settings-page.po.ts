import type { Locator, Page } from "@playwright/test";

/** Locators and user actions for Platform → Settings → Agent storage. Assertions live in the spec. */
export class AgentStorageSizesSettingsPage {
  constructor(private page: Page) {}

  async goto() {
    await this.page.goto("/dashboard/platform/settings?section=agent-storage");
  }

  heading(): Locator {
    return this.page.getByRole("heading", { name: "Agent storage", level: 1 });
  }

  row(name: string): Locator {
    return this.page.getByTestId(`agent-storage-size-row-${name}`);
  }

  /** Why an action in the open menu is unavailable. */
  actionNote(): Locator {
    return this.page.getByTestId("agent-storage-size-action-note");
  }

  enabledSwitch(name: string): Locator {
    return this.page.getByRole("switch", { name: `${name} enabled`, exact: true });
  }

  async openActions(name: string) {
    await this.page.getByRole("button", { name: `${name} actions`, exact: true }).click();
  }

  action(name: "Edit" | "Make default" | "Delete"): Locator {
    return this.page.getByRole("menuitem", { name, exact: true });
  }

  async addSize() {
    await this.page.getByRole("button", { name: "Add size" }).click();
  }

  dialog(): Locator {
    return this.page.getByTestId("agent-storage-size-dialog");
  }

  field(label: "Name" | "Storage (GiB)"): Locator {
    return this.dialog().getByLabel(label, { exact: true });
  }

  async fill(values: Partial<Record<"Name" | "Storage (GiB)", string>>) {
    for (const [label, value] of Object.entries(values)) {
      await this.field(label as "Name" | "Storage (GiB)").fill(value);
    }
  }

  async submit() {
    await this.dialog().locator('button[type="submit"]').click();
  }

  confirmDialog(): Locator {
    return this.page.getByRole("dialog");
  }

  confirm(name: "Make default" | "Disable size"): Locator {
    return this.confirmDialog().getByRole("button", { name, exact: true });
  }

  confirmDelete(): Locator {
    return this.page.getByRole("button", { name: "Delete size" });
  }
}
