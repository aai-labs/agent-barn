import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { mockSlackLinkRequest } from "../fixtures/slack-links";
import { DataSupport } from "../pages/data-support/data-support.po";
import { SlackLinkConfirmPage } from "../pages/slack-link-confirm.po";

const TOKEN = "s3cret-link-token-from-slack-0123456789";

async function signIn(page: Page) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  return data;
}

test.describe("Linking Slack from the link sent in Slack", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("shows who the link would make the Member, links on confirmation and clears the secret", async ({
    page,
  }) => {
    const data = await signIn(page);
    const slack = await data.slackLinks.interceptSlackLinkRequests({ requests: { [TOKEN]: mockSlackLinkRequest() } });
    const confirm = new SlackLinkConfirmPage(page);

    await confirm.goto(TEST_ORG_ID, TOKEN);

    await expect(confirm.card()).toContainText("Grace Hopper in Acme Corp will be linked to");
    await expect(confirm.card()).toContainText("in AAI Labs");
    await expect(confirm.card()).toContainText("Only continue if this is your own Slack account.");
    // The secret leaves the address bar as soon as it is read.
    await expect(page).toHaveURL(new RegExp(`/dashboard/${TEST_ORG_ID}/slack-link$`));
    expect(slack.links()).toHaveLength(0);

    await confirm.linkButton().click();

    await expect(confirm.card().getByRole("status")).toHaveText("Linked.");
    await expect(confirm.card()).toContainText("Agents in Acme Corp now act for you when Grace Hopper writes to them.");
    expect(slack.links()).toHaveLength(1);
    // The secret only ever travels in request bodies (looked up, then confirmed).
    expect(slack.tokens().at(-1)).toBe(TOKEN);
    expect(new Set(slack.tokens())).toEqual(new Set([TOKEN]));
  });

  test("an expired or used link says how to get a new one", async ({ page }) => {
    const data = await signIn(page);
    await data.slackLinks.interceptSlackLinkRequests();
    const confirm = new SlackLinkConfirmPage(page);

    await confirm.goto(TEST_ORG_ID, TOKEN);

    await expect(confirm.card().getByRole("alert")).toContainText("For a new one, ask an Agent of the Organization in Slack");
    await expect(confirm.linkButton()).toHaveCount(0);
  });

  test("without the link from Slack the page explains where it comes from", async ({ page }) => {
    const data = await signIn(page);
    const slack = await data.slackLinks.interceptSlackLinkRequests();
    const confirm = new SlackLinkConfirmPage(page);

    await confirm.goto(TEST_ORG_ID);

    await expect(confirm.card().getByRole("alert")).toContainText("This page needs the link Agent Barn sent you in Slack.");
    expect(slack.tokens()).toEqual([]);
  });
});
