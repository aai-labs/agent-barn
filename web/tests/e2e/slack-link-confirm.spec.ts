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

  test("shows who the link would make the Member, links on confirmation and clears the secret", async ({ page }) => {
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

    await expect(confirm.card().getByRole("alert")).toContainText(
      "For a new one, ask an Agent of the Organization in Slack",
    );
    await expect(confirm.linkButton()).toHaveCount(0);
  });

  test("a signed-out Member logs in and comes back to the link, whose secret never enters a URL", async ({ page }) => {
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
    await expect(confirm.card().getByRole("alert")).toContainText(
      "This page needs the link Agent Barn sent you in Slack.",
    );
  });

  test.describe("the secret kept while signing in", () => {
    const NEEDS_LINK = "This page needs the link Agent Barn sent you in Slack.";

    /** Opens `path` signed out, so the session ends there and the browser goes to log in. */
    async function openSignedOut(page: Page, path: string) {
      await page.goto(path);
      await page.waitForURL(/\/login(\?|$)/);
    }

    /** Signs in the way Google does: a full page load of `path`, without the fragment. */
    async function returnSignedIn(page: Page, data: DataSupport, path: string) {
      await page.unroute("**/api/v1/auth/refresh");
      await data.auth.interceptRefreshRequest();
      await page.goto(path);
    }

    async function setUp(page: Page) {
      const data = new DataSupport(page);
      await page.route("**/api/v1/auth/refresh", (route) =>
        route.fulfill({ status: 401, json: { detail: "Expired" } }),
      );
      await data.users.interceptGetUserContextRequest();
      await data.users.interceptGetOrganizationsRequest();
      const slack = await data.slackLinks.interceptSlackLinkRequests({ requests: { [TOKEN]: mockSlackLinkRequest() } });
      return { data, slack, confirm: new SlackLinkConfirmPage(page) };
    }

    const slackLinkPath = `/dashboard/${TEST_ORG_ID}/slack-link`;

    test("is gone once 15 minutes have passed", async ({ page }) => {
      await page.clock.install();
      const { data, slack, confirm } = await setUp(page);

      await openSignedOut(page, `${slackLinkPath}#${TOKEN}`);
      await page.clock.fastForward("15:01");
      await returnSignedIn(page, data, slackLinkPath);

      await expect(confirm.card().getByRole("alert")).toContainText(NEEDS_LINK);
      expect(slack.tokens()).toEqual([]);
    });

    test("is gone if the clock was set back after it was kept", async ({ page }) => {
      const keptAt = new Date("2026-12-15T12:00:00Z");
      await page.clock.install({ time: keptAt });
      const { data, slack, confirm } = await setUp(page);

      await openSignedOut(page, `${slackLinkPath}#${TOKEN}`);
      await page.clock.setSystemTime(new Date(keptAt.getTime() - 60_000));
      await returnSignedIn(page, data, slackLinkPath);

      await expect(confirm.card().getByRole("alert")).toContainText(NEEDS_LINK);
      expect(slack.tokens()).toEqual([]);
    });

    test("is given back only to the exact page it was kept for", async ({ page }) => {
      const { data, slack, confirm } = await setUp(page);

      await openSignedOut(page, `${slackLinkPath}?from=slack#${TOKEN}`);
      await returnSignedIn(page, data, slackLinkPath);

      await expect(confirm.card().getByRole("alert")).toContainText(NEEDS_LINK);
      expect(slack.tokens()).toEqual([]);
    });

    test("is not kept for any other page, and another page's session ending drops it", async ({ page }) => {
      await setUp(page);
      const kept = () => page.evaluate(() => sessionStorage.getItem("agentbarn.return-fragment"));

      await openSignedOut(page, `/dashboard/${TEST_ORG_ID}#${TOKEN}`);
      expect(await kept()).toBeNull();

      await openSignedOut(page, `${slackLinkPath}#${TOKEN}`);
      expect(await kept()).toContain(TOKEN);
      await openSignedOut(page, `/dashboard/${TEST_ORG_ID}/agents`);
      expect(await kept()).toBeNull();
    });
  });

  test("without the link from Slack the page explains where it comes from", async ({ page }) => {
    const data = await signIn(page);
    const slack = await data.slackLinks.interceptSlackLinkRequests();
    const confirm = new SlackLinkConfirmPage(page);

    await confirm.goto(TEST_ORG_ID);

    await expect(confirm.card().getByRole("alert")).toContainText(
      "This page needs the link Agent Barn sent you in Slack.",
    );
    expect(slack.tokens()).toEqual([]);
  });
});
