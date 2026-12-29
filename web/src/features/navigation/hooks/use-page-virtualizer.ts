import { useVirtualizer, useWindowVirtualizer } from "@tanstack/react-virtual";
import { useCallback, useLayoutEffect, useRef, useState } from "react";

import { PAGE_SCROLL_SELECTOR } from "../page-scroll";
import { useIsDesktop } from "./use-is-desktop";

function pageColumn() {
  return document.querySelector<HTMLElement>(PAGE_SCROLL_SELECTOR);
}

/**
 * A virtualized list that scrolls with the page: the page column on desktop, the window
 * on phones (`page-scroll`). Put `listRef` on the element the rows are measured from; its
 * distance from the top of what scrolls becomes the virtualizer's `scrollMargin`, measured
 * again after every render, since content above the list can load and change its height.
 */
export function usePageVirtualizer(options: {
  count: number;
  estimateSize: (index: number) => number;
  overscan?: number;
}) {
  const isDesktop = useIsDesktop();
  const [scrollMargin, setScrollMargin] = useState(0);
  const listNode = useRef<HTMLElement | null>(null);

  const inWindow = useWindowVirtualizer({ ...options, scrollMargin, enabled: !isDesktop });
  const inColumn = useVirtualizer({ ...options, scrollMargin, enabled: isDesktop, getScrollElement: pageColumn });

  const listRef = useCallback((node: HTMLElement | null) => {
    listNode.current = node;
  }, []);

  useLayoutEffect(() => {
    const node = listNode.current;
    if (!node) return;
    const top = node.getBoundingClientRect().top;
    const column = isDesktop ? pageColumn() : null;
    const margin = column ? top - column.getBoundingClientRect().top + column.scrollTop : top + window.scrollY;
    // Unchanged margins leave the state alone, so this does not render again.
    setScrollMargin((previous) => (Math.abs(previous - margin) < 1 ? previous : margin));
  });

  return { virtualizer: isDesktop ? inColumn : inWindow, listRef };
}
