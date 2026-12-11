import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import UserContext from "../fixtures/user-context.json";
import {
  EMAIL_SLACK_LINK_ID,
  NEW_SLACK_LINK_ID,
  mockSlackLink,
  mockSlackLinksOfBothMethods,
} from "../fixtures/slack-links";
import { AccountSlackLinksPage } from "../pages/account-slack-links.po";
import { AppNavigation } from "../pages/app-navigation.po";
import { DataSupport } from "../pages/data-support/data-support.po";

const SECOND_ORG_ID = "33333333-3333-4333-8333-333333333333";

async function signIn(page: Page, userContext?: unknown) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest({ userContext });
  await data.users.interceptGetOrganizationsRequest();
  return data;
}

test.describe("Account Slack links", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("lists links made by email and from Slack", async ({ page }) => {
    const data = await signIn(page);
    await data.slackLinks.interceptSlackLinkRequests({ links: mockSlackLinksOfBothMethods });
    const account = new AccountSlackLinksPage(page);

    await account.goto();

    await expect(account.heading()).toBeVisible();
    await expect(account.section()).toContainText("act for you in AAI Labs");
    await expect(account.section()).toContainText("Slack email matches your verified Agent Barn email");
    await expect(account.links()).toHaveCount(2);
    await expect(account.link("Grace Hopper")).toContainText("in Acme Corp");
    await expect(account.link("Grace Hopper")).toContainText("Linked by email");
    // Without names the link falls back to the Slack ids.
    await expect(account.link("U02GRACE")).toContainText("in T02LABS");
    await expect(account.link("U02GRACE")).toContainText("Linked from Slack");
  });

  test("shows the empty state", async ({ page }) => {
    const data = await signIn(page);
    await data.slackLinks.interceptSlackLinkRequests();
    const account = new AccountSlackLinksPage(page);

    await account.goto();

    await expect(account.section().getByText("No Slack accounts linked yet.")).toBeVisible();
    // Linking starts in Slack: the page says to ask an Agent there.
    await expect(account.section()).toContainText(
      "To link another Slack account, message any of AAI Labs's Agents in Slack and ask the Agent to link your Slack account.",
    );
    await expect(account.section().getByRole("button", { name: /link/i })).toHaveCount(0);
  });

  test("unlinks after confirmation", async ({ page }) => {
    const data = await signIn(page);
    const slack = await data.slackLinks.interceptSlackLinkRequests({ links: mockSlackLinksOfBothMethods });
    const account = new AccountSlackLinksPage(page);
    await account.goto();
    await expect(account.links()).toHaveCount(2);

    await account.unlinkButton("Grace Hopper", "Acme Corp").click();
    const dialog = account.confirmDialog();
    await expect(dialog).toContainText("Agents in Acme Corp stop acting for Grace Hopper in AAI Labs");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    expect(slack.deletedIds()).toEqual([]);

    await account.unlinkButton("Grace Hopper", "Acme Corp").click();
    await account.confirmDialog().getByRole("button", { name: "Unlink", exact: true }).click();

    await expect(account.links()).toHaveCount(1);
    await expect(account.link("U02GRACE")).toBeVisible();
    expect(slack.deletedIds()).toEqual([EMAIL_SLACK_LINK_ID]);
  });

  test("retries a list that failed to load", async ({ page }) => {
    const data = await signIn(page);
    const slack = await data.slackLinks.interceptSlackLinkRequests({
      links: mockSlackLinksOfBothMethods,
      listStatus: 500,
    });
    const account = new AccountSlackLinksPage(page);
    await account.goto();

    await expect(account.section().getByRole("alert")).toContainText(
      "Could not load your linked Slack accounts.",
      { timeout: 10_000 },
    );

    slack.setListStatus(200);
    await account.tryAgainButton().click();

    await expect(account.links()).toHaveCount(2);
    await expect(account.section().getByRole("alert")).toHaveCount(0);
  });

  test("explains when the Member is not in the Organization", async ({ page }) => {
    const data = await signIn(page);
    await data.slackLinks.interceptSlackLinkRequests({ listStatus: 403 });
    const account = new AccountSlackLinksPage(page);
    await account.goto();

    await expect(account.section().getByRole("alert")).toContainText("You are not a Member of this Organization", {
      timeout: 10_000,
    });
    await expect(account.section()).not.toContainText("To link another Slack account");
  });

  test("follows the Organization the Member last worked in", async ({ page }) => {
    const membership = UserContext.organization_users[0];
    const data = await signIn(page, {
      ...UserContext,
      organization_users: [
        membership,
        {
          ...membership,
          id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
          organization_id: SECOND_ORG_ID,
          role: "MEMBER",
          organization: { ...membership.organization, id: SECOND_ORG_ID, name: "Beta Studio" },
        },
      ],
    });
    await data.slackLinks.interceptSlackLinkRequests({ organizationId: TEST_ORG_ID, links: [mockSlackLink()] });
    await data.slackLinks.interceptSlackLinkRequests({
      organizationId: SECOND_ORG_ID,
      links: [mockSlackLink({ id: NEW_SLACK_LINK_ID, slack_team_name: "Beta Workspace", slack_user_name: "grace.b" })],
    });
    const navigation = new AppNavigation(page);
    const account = new AccountSlackLinksPage(page);

    await page.goto(`/dashboard/${SECOND_ORG_ID}`);
    await navigation.accountMenu().click();
    await navigation.chooseMenuItem("Account");

    await expect(account.section()).toContainText("act for you in Beta Studio");
    await expect(account.links()).toHaveCount(1);
    await expect(account.link("grace.b")).toContainText("in Beta Workspace");
    await expect(account.section()).not.toContainText("Acme Corp");
    await expect(account.section()).toContainText("any of Beta Studio's Agents in Slack");
  });
});
