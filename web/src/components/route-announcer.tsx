import { useRouter } from "@tanstack/react-router";
import { useEffect, useState } from "react";

/**
 * Tells assistive technology that a client-side navigation opened another page, which a
 * full page load would have done on its own: it announces the new page's title and moves
 * focus to its content. Only a change of path counts; a change of search parameters (a
 * tab, a thread, a filter) stays on the same page and keeps focus where it is.
 */
export function RouteAnnouncer() {
  const router = useRouter();
  const [announcement, setAnnouncement] = useState({ count: 0, text: "" });

  useEffect(() => {
    // The element focused when the navigation started: usually the link that was used.
    let focusedBefore: Element | null = null;

    const offBefore = router.subscribe("onBeforeNavigate", (event) => {
      if (event.pathChanged) focusedBefore = document.activeElement;
    });
    const offRendered = router.subscribe("onRendered", (event) => {
      // The first page is announced by the browser's own page load.
      if (!event.fromLocation || !event.pathChanged) return;
      setAnnouncement((previous) => ({ count: previous.count + 1, text: document.title }));

      // Leave focus alone if the new page already put it somewhere (an autofocused field).
      const active = document.activeElement;
      if (active && active !== document.body && active !== focusedBefore) return;
      const target = document.querySelector<HTMLElement>("main") ?? document.querySelector<HTMLElement>("h1");
      if (!target) return;
      if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
      target.dataset.routeFocus = "";
      target.focus({ preventScroll: true });
    });

    return () => {
      offBefore();
      offRendered();
    };
  }, [router]);

  return (
    // No role: pages keep `status` for their own messages.
    <div aria-live="polite" aria-atomic="true" className="sr-only" data-testid="route-announcer">
      {/* A new node each time, so a page with the same title as the last is still announced. */}
      {announcement.text && <p key={announcement.count}>{announcement.text}</p>}
    </div>
  );
}
