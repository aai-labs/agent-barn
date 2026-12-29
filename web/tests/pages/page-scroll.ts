import type { Page } from "@playwright/test";

import { PAGE_SCROLL_SELECTOR } from "@/features/navigation/page-scroll";

/**
 * Scrolls the dashboard page to its top or bottom. On desktop the page column scrolls,
 * not the window (`src/features/navigation/page-scroll.ts`); on phones the window does.
 */
export async function scrollPage(page: Page, to: "top" | "bottom") {
  await page.evaluate(
    ([selector, end]) => {
      const column = document.querySelector(selector);
      for (const target of [column, document.scrollingElement]) {
        if (target) target.scrollTop = end === "top" ? 0 : target.scrollHeight;
      }
    },
    [PAGE_SCROLL_SELECTOR, to] as const,
  );
}
