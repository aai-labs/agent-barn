import { expect, test, type Page } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { MOCK_AGENT_ID } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

/**
 * A page outside the dashboard that fails to load, after the account has, says the page
 * failed: the account is fine. Its code not arriving (a deploy replaced it while the tab
 * was open) is the failure here.
 */
const PAGES = [
  { name: "onboarding", path: "/onboarding", chunk: /\/assets\/onboarding-[\w-]+\.js$/ },
  {
    name: "an API connection link",
    path: `/connect/${TEST_ORG_ID}/${MOCK_AGENT_ID}`,
    chunk: /\/assets\/_agentId-[\w-]+\.js$/,
  },
  {
    name: "OAuth consent",
    path: "/oauth/consent?request=0f6b1b0e-3c1d-4f43-9a55-5d6f0c1f2a11",
    chunk: /\/assets\/consent-[\w-]+\.js$/,
  },
];

async function signedIn(page: Page) {
  const data = new DataSupport(page);
  await data.auth.interceptRefreshRequest();
  await data.users.interceptGetUserContextRequest();
  await data.users.interceptGetOrganizationsRequest();
  await data.onboarding.interceptGetOnboarding();
}

test.describe("A signed-in page outside the dashboard that fails", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  for (const { name, path, chunk } of PAGES) {
    test(`${name} says the page failed, not the account`, async ({ page }) => {
      await signedIn(page);
      await page.route(chunk, (route) => route.abort());

      await page.goto(path);

      await expect(page.getByText("We couldn't load this page")).toBeVisible();
      await expect(page.getByText("We couldn't load your account")).toHaveCount(0);

      // Once its code can arrive, Reload page brings the page back.
      await page.unroute(chunk);
      const code = page.waitForResponse((response) => chunk.test(new URL(response.url()).pathname));
      await page.getByRole("button", { name: "Reload page" }).click();
      expect((await code).ok()).toBe(true);
      await expect(page.getByText("We couldn't load this page")).toHaveCount(0);
    });
  }
});
