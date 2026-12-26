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

/**
 * The root an IntersectionObserver needs for an element on the page: the column while it
 * scrolls (desktop), otherwise the viewport (`null`). With the viewport as root on
 * desktop, the column clips the element first and the observer's `rootMargin` is lost.
 * Read when the observer is made, so a window crossing the breakpoint keeps the old root
 * until it is made again.
 */
export function pageScrollRoot(element: Element): HTMLElement | null {
  const column = document.querySelector<HTMLElement>(PAGE_SCROLL_SELECTOR);
  if (!column?.contains(element) || getComputedStyle(column).overflowY === "visible") return null;
  return column;
}
