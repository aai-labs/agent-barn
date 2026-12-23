import { expect, test } from "@playwright/test";

import { TEST_ORG_ID } from "../constants";
import { MOCK_AGENT_ID } from "../pages/data-support/agent-data-support.po";
import { DataSupport } from "../pages/data-support/data-support.po";

/**
 * A page outside the dashboard that fails to load, after the account has, says the page
 * failed: the account is fine. Its code not arriving (a deploy replaced it while the tab
 * was open) is the failure here. `heading` is what the page shows once it loads.
 */
const PAGES = [
  { name: "onboarding", path: "/onboarding", file: "_app/onboarding.tsx", heading: "Preparing your account" },
  {
    name: "an API connection link",
    path: `/connect/${TEST_ORG_ID}/${MOCK_AGENT_ID}`,
    file: "_app/connect/$orgId/$agentId.tsx",
    heading: "You don't have permission to add connections to this Agent",
  },
  {
    name: "OAuth consent",
    path: "/oauth/consent?request=0f6b1b0e-3c1d-4f43-9a55-5d6f0c1f2a11",
    file: "_app/oauth/consent.tsx",
    heading: "This connection request is no longer open",
  },
];

test.describe("A signed-in page outside the dashboard that fails", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  for (const { name, path, file, heading } of PAGES) {
    test(`${name} says the page failed, not the account`, async ({ page }) => {
      const data = new DataSupport(page);
      await data.auth.interceptRefreshRequest();
      await data.users.interceptGetUserContextRequest();
      await data.users.interceptGetOrganizationsRequest();
      await data.onboarding.interceptGetOnboarding();
      await data.routeCode.block(file);

      await page.goto(path);

      await expect(page.getByText("We couldn't load this page")).toBeVisible();
      await expect(page.getByText("We couldn't load your account")).toHaveCount(0);

      // Once its code can arrive, Reload page brings the page back.
      await data.routeCode.unblock(file);
      const code = data.routeCode.waitForCode(file);
      await page.getByRole("button", { name: "Reload page" }).click();
      expect((await code).ok()).toBe(true);
      await expect(page.getByRole("heading", { name: heading })).toBeVisible();
      await expect(page.getByText("We couldn't load this page")).toHaveCount(0);
      await expect(page.getByText("We couldn't load your account")).toHaveCount(0);
    });
  }
});
