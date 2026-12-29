import { Locator, Page } from "@playwright/test";

/** The page a link Agent Barn sent in Slack opens: the Member confirms linking that Slack account. */
export class SlackLinkConfirmPage {
  constructor(private page: Page) {}

  async goto(organizationId: string, token?: string) {
    await this.page.goto(`/dashboard/${organizationId}/slack-link${token ? `#${token}` : ""}`);
  }

  card(): Locator {
    return this.page.getByRole("region", { name: "Link your Slack account" });
  }

  linkButton(): Locator {
    return this.card().getByRole("button", { name: "Link my Slack account" });
  }
}
