import { Locator, Page } from "@playwright/test";

/** Locators and user actions for Platform → Environment Health. Assertions live in the spec. */
export class EnvironmentHealthPage {
  constructor(private page: Page) {}

  async goto(part: "overview" | "agents" | "workloads" | "storage" = "overview") {
    const base = "/dashboard/platform/environment-health";
    await this.page.goto(part === "overview" ? base : `${base}/${part}`);
  }

  /** The links between the page's parts. */
  parts(): Locator {
    return this.page.getByRole("navigation", { name: "Environment health" });
  }

  attention(): Locator {
    return this.page.getByTestId("environment-attention");
  }

  heading(): Locator {
    return this.page.getByRole("heading", { level: 1, name: "Environment Health" });
  }

  level(): Locator {
    return this.page.getByTestId("environment-level");
  }

  sourcesNotice(): Locator {
    return this.page.getByTestId("environment-sources");
  }

  section(
    name: "capacity" | "services" | "agents" | "workloads" | "volumes" | "events" | "scheduled" | "idle",
  ): Locator {
    return this.page.getByTestId(`environment-${name}`);
  }

  capacityLine(resource: string): Locator {
    return this.page.getByTestId(`capacity-line-${resource}`);
  }

  capacityPeak(resource: string): Locator {
    return this.page.getByTestId(`capacity-peak-${resource}`);
  }

  capacityWarning(): Locator {
    return this.page.getByTestId("environment-capacity-warning");
  }

  service(name: string): Locator {
    return this.page.getByTestId(`service-${name}`);
  }

  failedAgents(): Locator {
    return this.page.getByTestId("failed-agent");
  }

  unhealthyRuntimes(): Locator {
    return this.page.getByTestId("unhealthy-runtime");
  }

  idleAgents(): Locator {
    return this.page.getByTestId("idle-agent");
  }

  backups(): Locator {
    return this.page.getByTestId("environment-backups");
  }

  jobEngineLink(): Locator {
    return this.page.getByTestId("environment-job-engine-link");
  }

  cronJob(name: string): Locator {
    return this.page.getByTestId(`cron-job-${name}`);
  }

  podIssues(): Locator {
    return this.page.getByTestId("pod-issue");
  }

  garageStorage(): Locator {
    return this.page.getByTestId("garage-storage");
  }

  volumeGroup(group: string): Locator {
    return this.page.getByTestId(`volume-group-${group}`);
  }

  /** One row per volume in the usage list, in the order shown. */
  volumeUsage(): Locator {
    return this.page.getByTestId("volume-usage");
  }

  volumeAttention(): Locator {
    return this.page.getByTestId("volume-attention");
  }

  leftovers(): Locator {
    return this.page.getByTestId("environment-leftovers");
  }

  leftoverAgent(verdict: "leftover" | "no_proof"): Locator {
    return this.page.locator(`[data-testid="leftover-agent"][data-verdict="${verdict}"]`);
  }

  async openQuotaDialog() {
    await this.page.getByTestId("environment-quota-open").click();
  }

  dialog(): Locator {
    return this.page.getByTestId("capacity-limits-dialog");
  }

  /** A quota line's text box, named as `kubectl describe quota` names the line. */
  quotaInput(label: string): Locator {
    return this.dialog().getByLabel(label, { exact: true });
  }

  saveButton(): Locator {
    return this.page.getByTestId("capacity-limits-save");
  }

  refreshButton(): Locator {
    return this.page.getByRole("button", { name: "Refresh" });
  }
}
