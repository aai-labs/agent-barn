import { type ComponentPropsWithRef, type MouseEvent, useEffect, useMemo, useRef } from "react";
import {
  useLocation,
  useParams as useRouteParams,
  useRouter as useTanStackRouter,
  useRouterState,
} from "@tanstack/react-router";

/**
 * The app's navigation surface: links and hooks that take a plain href string, over
 * TanStack Router. Feature code imports navigation from here, not from the router, so
 * every address in the app is built and read one way.
 */

const EXTERNAL = /^(?:[a-z][a-z0-9+.-]*:|\/\/)/i;

function splitHref(href: string): { to: string; search: Record<string, string | string[]>; hash?: string } {
  const url = new URL(href, "http://app.invalid");
  const search: Record<string, string | string[]> = {};
  for (const key of new Set(url.searchParams.keys())) {
    const values = url.searchParams.getAll(key);
    search[key] = values.length === 1 ? values[0] : values;
  }
  return { to: url.pathname, search, hash: url.hash ? url.hash.slice(1) : undefined };
}

type LinkProps = Omit<ComponentPropsWithRef<"a">, "href"> & {
  href: string;
  /** `false` keeps the router from loading the target's code on hover. */
  prefetch?: boolean;
  replace?: boolean;
  /** `false` keeps the scroll position across the navigation. */
  scroll?: boolean;
  /** Runs before a client-side navigation; `preventDefault()` cancels it. */
  onNavigate?: (event: { preventDefault: () => void }) => void;
};

/** How long a pointer rests on a link before its route's code loads. */
const PRELOAD_DELAY_MS = 50;

/**
 * A plain anchor that navigates client-side. It is not the router's own `Link`, which
 * marks the link for the current page (`aria-current`, an `active` class) by its own
 * rule; here the caller alone says which link is current.
 */
export function Link({
  href,
  prefetch,
  replace,
  scroll,
  onNavigate,
  onClick,
  onMouseEnter,
  onMouseLeave,
  onFocus,
  onTouchStart,
  target,
  ...anchorProps
}: LinkProps) {
  const router = useTanStackRouter();
  const preloadTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // A fragment-only or external address is the browser's to follow.
  const isInternal = !EXTERNAL.test(href) && !href.startsWith("#");
  const canPreload = isInternal && prefetch !== false;

  const preload = () => {
    if (!canPreload) return;
    const { to, search, hash } = splitHref(href);
    void router.preloadRoute({ to, search: search as never, hash }).catch(() => undefined);
  };
  const cancelPreload = () => {
    clearTimeout(preloadTimer.current);
    preloadTimer.current = undefined;
  };
  useEffect(() => cancelPreload, []);

  const handleClick = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event);
    if (event.defaultPrevented || !isInternal) return;
    // A modified or non-primary click, or another target, opens elsewhere.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (target && target !== "_self") return;
    onNavigate?.({ preventDefault: () => event.preventDefault() });
    if (event.defaultPrevented) return;
    event.preventDefault();
    cancelPreload();
    void router.navigate({ href, replace, resetScroll: scroll });
  };

  return (
    <a
      {...anchorProps}
      href={href}
      target={target}
      onClick={handleClick}
      onMouseEnter={(event) => {
        onMouseEnter?.(event);
        if (canPreload && !preloadTimer.current) preloadTimer.current = setTimeout(preload, PRELOAD_DELAY_MS);
      }}
      onMouseLeave={(event) => {
        onMouseLeave?.(event);
        cancelPreload();
      }}
      onFocus={(event) => {
        onFocus?.(event);
        preload();
      }}
      onTouchStart={(event) => {
        onTouchStart?.(event);
        preload();
      }}
    />
  );
}

export default Link;

export interface AppRouter {
  push: (href: string, options?: { scroll?: boolean }) => void;
  replace: (href: string, options?: { scroll?: boolean }) => void;
  back: () => void;
  forward: () => void;
  /** Loads the target route's code ahead of a navigation. */
  prefetch: (href: string) => void;
  refresh: () => void;
}

/** Imperative navigation by href. The returned object keeps its identity across renders. */
export function useRouter(): AppRouter {
  const router = useTanStackRouter();
  return useMemo<AppRouter>(() => {
    const go = (href: string, replace: boolean, options?: { scroll?: boolean }) => {
      if (EXTERNAL.test(href)) {
        if (replace) window.location.replace(href);
        else window.location.assign(href);
        return;
      }
      void router.navigate({ href, replace, resetScroll: options?.scroll });
    };
    return {
      push: (href, options) => go(href, false, options),
      replace: (href, options) => go(href, true, options),
      back: () => router.history.back(),
      forward: () => router.history.forward(),
      prefetch: (href) => {
        if (EXTERNAL.test(href)) return;
        // Code only. A link's hover also starts the page's reads; a prefetch names a page
        // the person may never open, so it asks the API nothing.
        const [matchedRoutes] = router.getMatchedRoutes(splitHref(href).to);
        for (const route of matchedRoutes) void router.loadRouteChunk(route)?.catch(() => undefined);
      },
      refresh: () => void router.invalidate(),
    };
  }, [router]);
}

/** The address's path. It changes as soon as a navigation starts, before the new page renders. */
export function usePathname(): string {
  return useLocation({ select: (location) => location.pathname });
}

/**
 * The path of the page on screen. During a navigation the router knows the new address
 * before the new page renders, so `usePathname` runs ahead of what is mounted. Anything
 * that decides what to mount around the page reads this one, or the old page would be
 * mounted again inside the new page's surroundings.
 */
export function useRenderedPathname(): string {
  return useRouterState({
    select: (state) => {
      const page = state.matches[state.matches.length - 1];
      // Only the root matched: nothing more specific is on screen (a not-found page).
      const pathname = !page || state.matches.length === 1 ? state.location.pathname : page.pathname;
      return pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
    },
  });
}

/** The address's query, read-only. A new object only when the query changes. */
export function useSearchParams(): URLSearchParams {
  const searchStr = useLocation({ select: (location) => location.searchStr });
  return useMemo(() => new URLSearchParams(searchStr), [searchStr]);
}

/** Every path parameter of the matched routes, by name. */
export function useParams<T extends Record<string, string> = Record<string, string>>(): T {
  return useRouteParams({ strict: false }) as unknown as T;
}
