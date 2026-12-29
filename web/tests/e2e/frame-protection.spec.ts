import { expect, test } from "@playwright/test";

/**
 * No page of the web app may be framed by another site: a framed consent page would let
 * it trick a signed-in person into approving an AI app.
 */
test.describe("Frame protection", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("every page refuses to be framed", async ({ request }) => {
    for (const path of ["/oauth/consent?request=unknown", "/login", "/login/", "/dashboard"]) {
      const response = await request.get(path, { maxRedirects: 0 });

      expect(response.headers()["x-frame-options"], path).toBe("DENY");
    }
  });

  test("the consent and login pages also forbid framing by policy", async ({ request }) => {
    for (const path of ["/oauth/consent?request=unknown", "/login", "/login/"]) {
      const response = await request.get(path, { maxRedirects: 0 });

      expect(response.headers()["content-security-policy"], path).toBe("frame-ancestors 'none'");
    }
  });
});
