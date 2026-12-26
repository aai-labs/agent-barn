import { expect, test } from "@playwright/test";

import { SHARE_TOKENS } from "../support/shared-transcript-fixtures.mjs";

/**
 * The public Share Link page (/s/{token}). The API sends the page and the web server
 * forwards the link to it, so the stub backend answers with that page from fixtures. The
 * API's own page (its card, policy and statuses) is covered by the API's tests.
 */
test.describe("Shared Transcript page", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("renders a hostile transcript as text, with no script, image or unsafe link", async ({ page, baseURL }) => {
    const offOrigin: string[] = [];
    page.on("request", (request) => {
      if (!request.url().startsWith(`${baseURL}/`)) offOrigin.push(request.url());
    });

    const response = await page.goto(`/s/${SHARE_TOKENS.hostile}`);

    expect(response?.status()).toBe(200);
    const headers = response?.headers() ?? {};
    expect(headers["content-security-policy"]).toContain("default-src 'none'");
    // Only the app's own script files run, never a script in a message; nothing is fetched.
    expect(headers["content-security-policy"]).toContain("script-src 'self';");
    expect(headers["content-security-policy"]).toMatch(/style-src 'self' 'nonce-[^']+'/);
    expect(headers["content-security-policy"]).not.toContain("'unsafe-inline'");
    expect(headers["content-security-policy"]).toContain("connect-src 'none'");
    expect(headers["content-security-policy"]).toContain("frame-ancestors 'none'");
    expect(headers["content-security-policy"]).toContain("font-src 'self'");
    expect(headers["x-robots-tag"]).toBe("noindex, nofollow");
    expect(headers["referrer-policy"]).toBe("no-referrer");

    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Fixing the greeting <b>bug</b>");
    await expect(page.getByText("with Support Bot", { exact: true })).toBeVisible();
    await expect(page.getByText("Web Chat", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "Agent Barn" }).first()).toHaveAttribute(
      "href",
      "https://agentbarn.dev",
    );

    const participant = page.locator(".message.participant");
    await expect(participant.getByText("User 1")).toBeVisible();
    await expect(participant).toContainText("<script>window.__pwned = true</script>");
    await expect(participant).toContainText('<iframe src="https://evil.example"></iframe>');
    await expect(participant).toContainText("[image: a cat photo]");

    expect(await page.locator(".transcript").locator("script, img, iframe").count()).toBe(0);
    expect(await page.evaluate(() => (window as { __pwned?: boolean }).__pwned)).toBeUndefined();
    expect(offOrigin).toEqual([]);

    const links = participant.locator("a");
    await expect(links).toHaveCount(1);
    await expect(links.first()).toHaveAttribute("href", "https://example.com/docs");
    await expect(links.first()).toHaveAttribute("rel", "nofollow noopener noreferrer");
    await expect(participant.getByText("click me")).toBeVisible();
  });

  test("highlights code and renders markdown in the Agent's reply", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.hostile}`);

    const reply = page.locator(".message.agent");
    await expect(reply.locator(".sender")).toHaveText("Support BotAgent");
    await expect(reply.getByRole("heading", { name: "Summary" })).toBeVisible();
    await expect(reply.locator("code.language-python .hljs-keyword").first()).toHaveText("def");
    await expect(reply.getByRole("table")).toContainText("Build");
    await expect(reply.getByRole("checkbox")).toBeChecked();
  });

  test("shows a Web Chat conversation in one card, like a thread", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.hostile}`);

    const card = page.locator(".transcript > .card");
    await expect(card).toHaveCount(1);
    await expect(card.locator(".message")).toHaveCount(2);
    const [cardBackground, pageBackground] = await Promise.all([
      card.evaluate((el) => getComputedStyle(el).backgroundColor),
      page.locator("body").evaluate((el) => getComputedStyle(el).backgroundColor),
    ]);
    expect(cardBackground).not.toBe(pageBackground);
  });

  test("draws a list with paragraphs and nested items without blank lines", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.hostile}`);

    const reply = page.locator(".message.agent .body");
    const item = reply.locator("ol > li").first();
    const lead = item.locator("> p");
    const nested = item.locator("> ul");
    await expect(lead).toHaveText("SBP-564: Fix paragraph breaks");
    const [itemBox, leadBox, nestedBox] = await Promise.all([item, lead, nested].map((l) => l.boundingBox()));
    const line = leadBox!.height;
    // The item's text starts on its own first line, and its bullets follow straight after it.
    expect(leadBox!.y - itemBox!.y).toBeLessThan(2);
    expect(nestedBox!.y - (leadBox!.y + leadBox!.height)).toBeLessThan(line / 2);
    const bullets = await nested
      .locator("> li")
      .evaluateAll((items) => items.map((li) => li.getBoundingClientRect().y));
    expect(bullets[1] - bullets[0]).toBeLessThan(line * 1.5);
    // A single line break inside an item still breaks the line.
    const soft = reply.getByText(/Kept on/);
    expect((await soft.boundingBox())!.height).toBeGreaterThan(line * 1.5);
  });

  test("shows the unfurl metadata without message text", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.hostile}`);

    await expect(page.locator('meta[property="og:title"]')).toHaveAttribute(
      "content",
      "Fixing the greeting <b>bug</b>",
    );
    await expect(page.locator('meta[property="og:image"]')).toHaveAttribute("content", /\/share-card\.png$/);
    await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", /^noindex, nofollow/);
    const head = await page.locator("head").innerHTML();
    expect(head).not.toContain("pwned");
  });

  test("offers no download: the page is the only copy", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.hostile}`);
    await expect(page.getByRole("link", { name: /download/i })).toHaveCount(0);

    await page.goto(`/s/${SHARE_TOKENS.hostile}/download`);
    await expect(page.getByRole("heading", { name: "Page not found" })).toBeVisible();
  });

  test("paths around the page get the dashboard's own not-found page, outside the page's policy", async ({ page }) => {
    for (const path of ["/s", `/s/${SHARE_TOKENS.hostile}/download`]) {
      const response = await page.goto(path);

      // The page's policy would block the dashboard's own scripts and leave it loading.
      expect(response?.headers()["content-security-policy"]).toBeUndefined();
      await expect(page.getByRole("heading", { name: "Page not found" })).toBeVisible();
    }
  });

  test("reads as a chat: people on the right, the Agent on the left, each thread in its own card", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.threads}`);

    // Messages outside any thread share a card with no header; each thread is a card of its own.
    await expect(page.locator(".transcript > .card .message")).toHaveText(["1User 1Morning all"]);
    await expect(page.locator(".transcript > .card summary")).toHaveCount(0);
    const threads = page.locator("details.thread");
    await expect(threads).toHaveCount(2);
    await expect(threads.nth(0).locator("summary")).toContainText("3 messages");
    await expect(threads.nth(0).locator("summary")).toContainText("with User 2 and Ella");
    await expect(threads.nth(0).locator("summary .faces .avatar")).toHaveText(["2", "E"]);

    // Each person keeps one tint, by order of appearance; an avatar shows a numbered user's number.
    await expect(page.locator(".message.participant.p1").first()).toContainText("Morning all");
    await expect(threads.nth(0).locator(".message.participant.p2")).toHaveCount(2);
    await expect(threads.nth(0).locator(".message.participant .avatar").first()).toHaveText("2");

    // People's bubbles sit on the right of the card, the Agent's words on the left.
    const card = await threads.nth(0).boundingBox();
    const person = await threads.nth(0).locator(".message.participant .body").first().boundingBox();
    const agent = await threads.nth(0).locator(".message.agent .body").boundingBox();
    const right = (card?.x ?? 0) + (card?.width ?? 0);
    expect(right - ((person?.x ?? 0) + (person?.width ?? 0))).toBeLessThan(48);
    expect((agent?.x ?? 1000) - (card?.x ?? 0)).toBeLessThan(96);

    // A folded card shows the first line a person wrote with words in it: a bare mention
    // and the Agent's reply to it tell threads apart from nothing.
    const first = threads.nth(1).locator("summary .first");
    await expect(first).toBeHidden();
    await threads.nth(1).locator("summary").click();
    await expect(first).toBeVisible();
    await expect(first).toHaveText("Deploy is done");
    await expect(threads.nth(1).locator(".message")).toHaveCount(3);
    await expect(threads.nth(1).locator(".message").first()).toBeHidden();
    await expect(threads.nth(0).getByText("Which account?")).toBeVisible();
  });

  test("switches between light and dark without any script, starting from the system's theme", async ({ page }) => {
    const background = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const button = page.locator("label.theme");

    await page.emulateMedia({ colorScheme: "light" });
    await page.goto(`/s/${SHARE_TOKENS.threads}`);
    await expect(button).toBeVisible();
    expect(await background()).toBe("rgb(245, 245, 243)");
    await expect(page.getByRole("checkbox", { name: "Switch to dark theme" })).toHaveCount(1);
    await button.click();
    expect(await background()).toBe("rgb(23, 24, 27)");
    await expect(page.getByRole("checkbox", { name: "Switch to light theme" })).toHaveCount(1);

    // On a dark system the page starts dark and the same control offers light.
    await page.emulateMedia({ colorScheme: "dark" });
    await page.reload();
    await expect(button).toBeVisible();
    expect(await background()).toBe("rgb(23, 24, 27)");
    await expect(page.getByRole("checkbox", { name: "Switch to light theme" })).toHaveCount(1);
    await button.click();
    expect(await background()).toBe("rgb(245, 245, 243)");
  });

  test("names the speaker only when the speaker changes", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.code}`);

    await expect(page.locator(".message.agent")).toHaveCount(4);
    await expect(page.locator(".message.agent .sender")).toHaveCount(1);
    await expect(page.locator(".message.agent .avatar")).toHaveCount(1);
  });

  test("always closes with the Agent Barn band, sending readers to sign up only where they can", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.hostile}`);
    const band = page.getByRole("region", { name: "Agent Barn" });
    await expect(band.getByRole("heading")).toHaveText("Run your AI agents from one place.");
    await expect(band.getByRole("link", { name: "Get started" })).toHaveAttribute("href", "/signup");

    // This installation has self sign-up off, so the band leads to Agent Barn's site instead.
    await page.goto(`/s/${SHARE_TOKENS.threads}`);
    await expect(band.getByRole("link", { name: "Get started" })).toHaveAttribute("href", "https://agentbarn.dev");
    await expect(page.locator(".site-header").getByRole("link", { name: "Get started" })).toHaveCount(0);
  });

  test("highlights only blocks that name a language and are not too long", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.code}`);
    const bodies = page.locator(".message .body");

    // No guessing: a block without a language stays plain, which keeps rendering cheap.
    await expect(bodies.nth(0).locator("code [class^='hljs-']")).toHaveCount(0);
    await expect(bodies.nth(1).locator("code .hljs-keyword").first()).toHaveText("const");
    // Over 20,000 characters, a named block is shown plain too.
    await expect(bodies.nth(2).locator("code")).toContainText("reduce((a, b) => a + b, 0)");
    await expect(bodies.nth(2).locator("code [class^='hljs-']")).toHaveCount(0);
  });

  test("shows a message as plain text when rendering its markdown would be too slow or would fail", async ({
    page,
  }) => {
    const response = await page.goto(`/s/${SHARE_TOKENS.heavy}`);

    expect(response?.status()).toBe(200);
    const bodies = page.locator(".message .body");
    await expect(bodies.nth(0).locator("strong")).toHaveText("Fine");
    // Too deeply nested, too long, too many table cells: each shown as written.
    for (const index of [1, 2, 3]) {
      await expect(bodies.nth(index).locator("> p.plain")).toHaveCount(1);
      await expect(bodies.nth(index).locator("strong, blockquote, table")).toHaveCount(0);
    }
    await expect(bodies.nth(2)).toContainText("**Too long**");
    await expect(bodies.nth(4).getByRole("table")).toHaveCount(1);
    // A wide header over thousands of one-word lines: millions of cells if drawn as a table.
    await expect(bodies.nth(5).locator("> p.plain")).toHaveCount(1);
    await expect(bodies.nth(5).locator("table")).toHaveCount(0);
  });

  test("fades the rendered markdown in over the text it replaces, unless the reader asks for less motion", async ({
    page,
  }) => {
    const animation = () =>
      page.locator(".message.agent .body > .rendered").evaluate((el) => getComputedStyle(el).animationName);

    await page.goto(`/s/${SHARE_TOKENS.hostile}`);
    expect(await animation()).toBe("rendered-in");

    await page.emulateMedia({ reducedMotion: "reduce" });
    expect(await animation()).toBe("none");
  });

  test("says it needs script to a browser that runs none, and still names the share", async ({ browser }) => {
    const context = await browser.newContext({ javaScriptEnabled: false, storageState: { cookies: [], origins: [] } });
    const page = await context.newPage();
    await page.goto(`/s/${SHARE_TOKENS.hostile}`);

    await expect(page).toHaveTitle("Fixing the greeting <b>bug</b> · Agent Barn");
    await expect(page.locator(".message")).toHaveCount(0);
    await context.close();
  });

  test("aligns table columns with classes, since the page allows no inline style", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.code}`);
    const table = page.locator(".message .body").nth(3).getByRole("table");

    await expect(table.getByRole("cell")).toHaveCount(3);
    await expect(table.locator("[style]")).toHaveCount(0);
    const aligned = await table
      .getByRole("cell")
      .evaluateAll((cells) => cells.map((cell) => getComputedStyle(cell).textAlign));
    expect(aligned).toEqual(["left", "center", "right"]);
  });

  test("answers unknown links with the same not-found page", async ({ page }) => {
    // A path that isn't a token's shape opens nothing either.
    for (const path of [`/s/${SHARE_TOKENS.unknown}`, `/s/${SHARE_TOKENS.malformed}`]) {
      const response = await page.goto(path);
      expect(response?.status()).toBe(404);
      await expect(page.getByRole("heading", { name: "Shared chat not found" })).toBeVisible();
    }

    // Every reason reads the same, so the page lists them all and never says which one it was.
    await expect(page.getByRole("list", { name: "Why a link stops working" }).getByRole("listitem")).toHaveText([
      "The link was mistyped or cut short.",
      "The person who shared it revoked it.",
      "It was taken down.",
      "The Agent it came from was deleted.",
    ]);
    const band = page.getByRole("region", { name: "Agent Barn" });
    await expect(band.getByRole("link", { name: "Get started" })).toHaveAttribute("href", "https://agentbarn.dev");
    await expect(page.getByRole("link", { name: "Agent Barn", exact: true })).toHaveAttribute(
      "href",
      "https://agentbarn.dev",
    );
  });

  test("tells readers to come back when the link is busy", async ({ page }) => {
    const response = await page.goto(`/s/${SHARE_TOKENS.busy}`);

    expect(response?.status()).toBe(429);
    await expect(page.getByRole("heading", { name: "This page is busy" })).toBeVisible();
  });

  for (const token of [SHARE_TOKENS.failing, SHARE_TOKENS.unreachable]) {
    test(`says the chat can't be shown, not that the link is gone, when the API fails (${token.slice(0, 7)})`, async ({
      page,
    }) => {
      const response = await page.goto(`/s/${token}`);

      // The web server answers for the API, with a page that shows nothing anyone wrote.
      expect(response?.status()).toBe(503);
      expect(response?.headers()["content-security-policy"]).toContain("default-src 'none'");
      await expect(page.getByRole("heading", { name: "This chat can't be shown right now" })).toBeVisible();
      await expect(page.getByRole("list", { name: "Why a link stops working" })).toHaveCount(0);
    });
  }

  test("says the chat can't be shown when the page can't read what the API sent", async ({ page }) => {
    await page.goto(`/s/${SHARE_TOKENS.garbled}`);

    await expect(page.getByRole("heading", { name: "This chat can't be shown right now" })).toBeVisible();
  });

  test("loads none of the dashboard: only the page's own script and what it imports", async ({ page }) => {
    const scripts: string[] = [];
    page.on("request", (request) => {
      if (request.resourceType() === "script") scripts.push(new URL(request.url()).pathname);
    });
    await page.goto(`/s/${SHARE_TOKENS.hostile}`);
    await expect(page.locator(".message.agent .body > .rendered")).toBeVisible();

    expect(scripts[0]).toBe("/share/entry.js");
    expect(await page.evaluate(() => "__earlyRefresh" in window)).toBe(false);
  });

  test("serves the page's fonts from its own origin", async ({ request }) => {
    const response = await request.get("/fonts/share/general-sans-700.woff2");

    expect(response.status()).toBe(200);
  });

  test("serves a generic unfurl image", async ({ request }) => {
    const response = await request.get("/share-card.png");

    expect(response.status()).toBe(200);
    expect(response.headers()["content-type"]).toBe("image/png");
  });
});
