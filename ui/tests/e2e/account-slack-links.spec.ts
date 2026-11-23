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

  test("lists links made by email and with a code", async ({ page }) => {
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
    await expect(account.link("U02GRACE")).toContainText("Linked with a code");
  });

  test("shows the empty state", async ({ page }) => {
    const data = await signIn(page);
    await data.slackLinks.interceptSlackLinkRequests();
    const account = new AccountSlackLinksPage(page);

    await account.goto();

    await expect(account.section().getByText("No Slack accounts linked yet.")).toBeVisible();
    await expect(account.linkButton()).toBeVisible();
  });

  test("issues a code to send in Slack, copies it and replaces it", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const data = await signIn(page);
    const slack = await data.slackLinks.interceptSlackLinkRequests();
    const account = new AccountSlackLinksPage(page);
    await account.goto();

    await account.linkButton().click();

    await expect(account.code()).toHaveText("K7QM-3XPA");
    await expect(account.codePanel()).toContainText(
      "Send this code in a direct message to any of this Organization's Agents in Slack.",
    );
    await expect(account.codePanel()).toContainText(/Expires in (10:00|9:\d\d)/);
    await account.copyCodeButton().click();
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe("K7QM-3XPA");

    await account.newCodeButton().click();
    await expect(account.code()).toHaveText("R2DN-8WLT");
    expect(slack.issuedCodes()).toBe(2);
  });

  test("hides the code once the Member's message in Slack links them", async ({ page }) => {
    const data = await signIn(page);
    const slack = await data.slackLinks.interceptSlackLinkRequests({ links: [mockSlackLink()] });
    const account = new AccountSlackLinksPage(page);
    await account.goto();
    await expect(account.links()).toHaveCount(1);

    await account.linkButton().click();
    await expect(account.code()).toBeVisible();
    const requestsWhileWaiting = slack.listRequests();
    slack.addLink(
      mockSlackLink({
        id: NEW_SLACK_LINK_ID,
        slack_team_id: "T03BETA",
        slack_team_name: "Beta Workspace",
        slack_user_name: "grace",
        method: "CODE",
      }),
    );

    await expect(account.links()).toHaveCount(2, { timeout: 10_000 });
    expect(slack.listRequests()).toBeGreaterThan(requestsWhileWaiting);
    await expect(account.codePanel()).toHaveCount(0);
    await expect(account.section().getByRole("status")).toHaveText("Slack account linked.");
    await expect(account.link("Beta Workspace")).toContainText("Linked with a code");

    // Polling stops with the code.
    const requestsAfterLink = slack.listRequests();
    await page.waitForTimeout(4_000);
    expect(slack.listRequests()).toBe(requestsAfterLink);
  });

  test("stops waiting when the code expires and offers a new one", async ({ page }) => {
    const data = await signIn(page);
    const slack = await data.slackLinks.interceptSlackLinkRequests({ codeLifetimeMs: 2_000 });
    const account = new AccountSlackLinksPage(page);
    await account.goto();

    await account.linkButton().click();
    await expect(account.code()).toBeVisible();
    await expect(account.codePanel()).toContainText("This code expired.", { timeout: 10_000 });
    await expect(account.code()).toHaveCount(0);

    const requestsAfterExpiry = slack.listRequests();
    await page.waitForTimeout(4_000);
    expect(slack.listRequests()).toBe(requestsAfterExpiry);

    await account.newCodeButton().click();
    await expect(account.code()).toHaveText("R2DN-8WLT");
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
    await expect(account.linkButton()).toHaveCount(0);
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
    const second = await data.slackLinks.interceptSlackLinkRequests({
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

    await account.linkButton().click();
    await expect(account.code()).toBeVisible();
    expect(second.issuedCodes()).toBe(1);
  });
});
