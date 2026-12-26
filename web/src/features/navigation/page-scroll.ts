/**
 * On desktop the page column scrolls, not the window, so the rail, path bar and panel
 * beside it never move. On phones the window scrolls. This names the column for the
 * router's scroll restoration and lets a page return to its top on either layout.
 */
export const PAGE_SCROLL_ID = "page";

export const PAGE_SCROLL_SELECTOR = `[data-scroll-restoration-id="${PAGE_SCROLL_ID}"]`;

/** Scrolls the page back to its top, whichever of the column or the window scrolls. */
export function scrollPageToTop() {
  document.querySelector(PAGE_SCROLL_SELECTOR)?.scrollTo({ top: 0 });
  window.scrollTo({ top: 0 });
}
