import { Suspense, useEffect } from "react";
import type { ReactNode } from "react";

import { LlmBudgetBanner } from "@/features/organizations/components/llm-budget-banner";
import { usePlatformView } from "@/features/organizations/hooks/use-platform-view";
import { cn } from "@/lib/utils";

import { DESKTOP_QUERY } from "../hooks/use-is-desktop";
import { PAGE_FRAME_CLASS, usePageFrame, type PageFrame } from "../hooks/use-page-frame";
import { PAGE_SCROLL_ID, PAGE_SCROLL_SELECTOR } from "../page-scroll";
import { ContextPanel } from "./context-panel";
import { MobileBottomBar } from "./mobile-bottom-bar";
import { MobileTopBar } from "./mobile-top-bar";
import { NavRail } from "./nav-rail";
import { PathBar } from "./path-bar";

/**
 * The dashboard frame. On desktop: the rail down the left edge, the path bar along the
 * top, and below it the navigation panel beside the page. On phones the rail becomes a
 * bottom bar and the panel a section sheet opened from the top bar.
 *
 * On desktop the frame is held to the window and only the page column scrolls, so the
 * rail, path bar and panel stay put; scrolling the window instead let macOS's overscroll
 * bounce carry them along. On phones the window scrolls.
 */
export function AppShell({ children }: { children: ReactNode }) {
  useFocusPageOnLoad();
  return (
    <div className="min-h-screen lg:flex lg:h-screen lg:overflow-hidden" style={{ background: "var(--bg)" }}>
      <NavRail />
      <div className="flex min-w-0 flex-1 flex-col">
        {/* The path bar, the panel and the phone bar read the URL's query, which needs a
            boundary. */}
        <Suspense fallback={null}>
          <PathBar />
        </Suspense>
        <div className="flex-1 lg:flex lg:min-h-0">
          <Suspense fallback={null}>
            <ContextPanel />
          </Suspense>
          {/* The frame reads the URL's query too; until it can, the page has the usual one. */}
          <Suspense fallback={<PageColumn frame="page">{children}</PageColumn>}>
            <FramedPageColumn>{children}</FramedPageColumn>
          </Suspense>
        </div>
      </div>
      <MobileBottomBar />
    </div>
  );
}

/**
 * On a fresh load nothing has focus, so the keyboard's scroll keys (Page Down, Space,
 * arrows) scroll the window, which on desktop no longer moves. Focusing the page content,
 * as `RouteAnnouncer` does after a navigation, sends them to the column instead.
 */
function useFocusPageOnLoad() {
  useEffect(() => {
    if (!window.matchMedia(DESKTOP_QUERY).matches) return;
    if (document.activeElement && document.activeElement !== document.body) return;
    const main = document.querySelector<HTMLElement>(`${PAGE_SCROLL_SELECTOR} main`);
    if (!main) return;
    if (!main.hasAttribute("tabindex")) main.setAttribute("tabindex", "-1");
    main.dataset.routeFocus = "";
    main.focus({ preventScroll: true });
  }, []);
}

function FramedPageColumn({ children }: { children: ReactNode }) {
  return <PageColumn frame={usePageFrame()}>{children}</PageColumn>;
}

/**
 * The page beside the navigation, in its frame (`usePageFrame`): every page's width and
 * margins come from here, never from the page. A frame that grows to the window's height
 * holds this column to it on desktop, so the page inside can fill it. On desktop this
 * column is the page's scroll container (`page-scroll`).
 */
function PageColumn({ frame, children }: { frame: PageFrame; children: ReactNode }) {
  const isPlatformView = usePlatformView();
  return (
    <div
      data-scroll-restoration-id={PAGE_SCROLL_ID}
      className={cn(
        "flex min-w-0 flex-1 flex-col pb-[calc(60px+env(safe-area-inset-bottom))] lg:min-h-0 lg:overflow-y-auto lg:pb-0",
        (frame === "fill" || frame === "tall") && "lg:h-[calc(100vh-3.5rem)]",
      )}
    >
      <Suspense fallback={null}>
        <MobileTopBar />
      </Suspense>
      {/* Exhausted only — the approaching-limit warning lives on the Costs page,
          where someone is already thinking about spend. It is about one Organization, so
          Platform View neither shows it nor asks for what it needs. */}
      {!isPlatformView && <LlmBudgetBanner show="exhausted" />}
      {/* w-full: .af-page centres itself with auto margins, which in a flex column would
          otherwise shrink it to its content. */}
      <main className={cn("w-full flex-1", PAGE_FRAME_CLASS[frame])}>{children}</main>
    </div>
  );
}
