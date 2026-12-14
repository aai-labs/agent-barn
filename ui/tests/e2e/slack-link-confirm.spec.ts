import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import authFixture from "../fixtures/auth.json";
import { LoginPage } from "../pages/login-page.po";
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

  test("a signed-out Member logs in and comes back to the link, whose secret never enters a URL", async ({
    page,
  }) => {
    const data = new DataSupport(page);
    await page.route("**/api/v1/auth/refresh", (route) => route.fulfill({ status: 401, json: { detail: "Expired" } }));
    await data.auth.interceptLogoutRequest();
    await data.auth.interceptLoginRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    const slack = await data.slackLinks.interceptSlackLinkRequests({ requests: { [TOKEN]: mockSlackLinkRequest() } });
    const urls: string[] = [];
    page.on("request", (request) => urls.push(request.url()));
    const confirm = new SlackLinkConfirmPage(page);

    await confirm.goto(TEST_ORG_ID, TOKEN);
    await page.waitForURL(/\/login\?next=/);
    expect(new URL(page.url()).searchParams.get("next")).toBe(`/dashboard/${TEST_ORG_ID}/slack-link`);
    await new LoginPage(page).login(authFixture.validUser.email, authFixture.validUser.password);

    await expect(confirm.card()).toContainText("Grace Hopper in Acme Corp will be linked to");
    await confirm.linkButton().click();
    await expect(confirm.card().getByRole("status")).toHaveText("Linked.");
    expect(new Set(slack.tokens())).toEqual(new Set([TOKEN]));
    expect(urls.filter((url) => url.includes(TOKEN))).toEqual([]);
  });

  test("the link survives Google sign-in's round trip through another site", async ({ page }) => {
    const data = new DataSupport(page);
    await page.route("**/api/v1/auth/refresh", (route) => route.fulfill({ status: 401, json: { detail: "Expired" } }));
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
    const slack = await data.slackLinks.interceptSlackLinkRequests({ requests: { [TOKEN]: mockSlackLinkRequest() } });
    const confirm = new SlackLinkConfirmPage(page);

    await confirm.goto(TEST_ORG_ID, TOKEN);
    await page.waitForURL(/\/login\?next=/);
    // Google signs the person in, and the API sends the browser back to `next`: a full page load, without the fragment.
    await page.unroute("**/api/v1/auth/refresh");
    await data.auth.interceptRefreshRequest();
    await page.goto(new URL(page.url()).searchParams.get("next") ?? "");

    await expect(confirm.card()).toContainText("Grace Hopper in Acme Corp will be linked to");
    expect(new Set(slack.tokens())).toEqual(new Set([TOKEN]));

    // The tab gives the secret back once: the page opened again without the link has none.
    await confirm.goto(TEST_ORG_ID);
    await expect(confirm.card().getByRole("alert")).toContainText("This page needs the link Agent Barn sent you in Slack.");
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
