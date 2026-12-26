import type { Page } from "@playwright/test";

/**
 * Scrolls the dashboard page to its top or bottom. On desktop the page column scrolls,
 * not the window (`src/features/navigation/page-scroll.ts`); on phones the window does.
 */
export async function scrollPage(page: Page, to: "top" | "bottom") {
  await page.evaluate((end) => {
    const column = document.querySelector('[data-scroll-restoration-id="page"]');
    for (const target of [column, document.scrollingElement]) {
      if (target) target.scrollTop = end === "top" ? 0 : target.scrollHeight;
    }
  }, to);
}
