import { Locator, Page } from "@playwright/test";

/** The Slack section of the Account page: the Member's own Slack links in the selected Organization. */
export class AccountSlackLinksPage {
  constructor(private page: Page) {}

  async goto() {
    await this.page.goto("/dashboard/account");
  }

  section(): Locator {
    return this.page.getByRole("region", { name: "Slack", exact: true });
  }

  heading(): Locator {
    return this.section().getByRole("heading", { name: "Slack", exact: true });
  }

  links(): Locator {
    return this.section().getByTestId("slack-link");
  }

  link(text: string): Locator {
    return this.links().filter({ hasText: text });
  }

  linkButton(): Locator {
    return this.section().getByRole("button", { name: "Link a Slack account" });
  }

  codePanel(): Locator {
    return this.section().getByRole("region", { name: "Slack link code" });
  }

  code(): Locator {
    return this.section().getByTestId("slack-link-code");
  }

  copyCodeButton(): Locator {
    return this.codePanel().getByRole("button", { name: "Copy code" });
  }

  newCodeButton(): Locator {
    return this.codePanel().getByRole("button", { name: "Get a new code" });
  }

  unlinkButton(slackUser: string, workspace: string): Locator {
    return this.section().getByRole("button", { name: `Unlink ${slackUser} in ${workspace}` });
  }

  confirmDialog(): Locator {
    return this.page.getByRole("dialog", { name: "Unlink Slack account?" });
  }

  tryAgainButton(): Locator {
    return this.section().getByRole("button", { name: "Try again" });
  }
}
