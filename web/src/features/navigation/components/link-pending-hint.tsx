/**
 * A thin bar along the bottom of a navigation link while its click waits. Navigation is
 * client-side and a link's code loads on hover, so nothing waits and it stays hidden.
 * It must render inside the link, which needs `position: relative`.
 */
export function LinkPendingHint() {
  return <span aria-hidden className="af-link-pending" data-pending={false} />;
}
