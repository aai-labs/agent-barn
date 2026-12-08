"use client";

import { type KeyboardEvent, type RefObject, useEffect, useRef, useState } from "react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { usePrefersReducedMotion } from "../hooks/use-prefers-reduced-motion";

const VIEWPORT_SELECTOR = '[data-slot="aui_thread-viewport"]';
const ACTIVE_LINE = 1 / 3;
const SCROLL_OFFSET_PX = 16;
const MIN_PROMPTS = 2;
const MAX_CORRECTIONS = 4;
const STILL_FRAMES = 2;
const USER_SCROLL_EVENTS = ["wheel", "touchstart", "keydown", "pointerdown"] as const;

export interface WebChatPrompt {
  id: string;
  preview: string;
}

function messageIn(viewport: Element, id: string) {
  return viewport.querySelector<HTMLElement>(`[data-message-id="${CSS.escape(id)}"]`);
}

function promptInView(viewport: HTMLElement, prompts: WebChatPrompt[]) {
  const box = viewport.getBoundingClientRect();
  const line = box.top + box.height * ACTIVE_LINE;
  let active = prompts[0]?.id;
  for (const prompt of prompts) {
    const message = messageIn(viewport, prompt.id);
    if (message && message.getBoundingClientRect().top <= line) active = prompt.id;
  }
  return active;
}

function scrollTopFor(viewport: HTMLElement, message: HTMLElement) {
  const top =
    viewport.scrollTop + message.getBoundingClientRect().top - viewport.getBoundingClientRect().top - SCROLL_OFFSET_PX;
  return Math.max(0, Math.min(top, viewport.scrollHeight - viewport.clientHeight));
}

function scrollToMessage(viewport: HTMLElement, message: HTMLElement, behavior: ScrollBehavior) {
  let frame = 0;
  let last = Number.NaN;
  let still = 0;
  let corrections = MAX_CORRECTIONS;
  const stop = () => {
    cancelAnimationFrame(frame);
    for (const type of USER_SCROLL_EVENTS) viewport.removeEventListener(type, stop);
  };
  const check = () => {
    still = viewport.scrollTop === last ? still + 1 : 0;
    last = viewport.scrollTop;
    if (still < STILL_FRAMES) {
      frame = requestAnimationFrame(check);
      return;
    }
    const top = scrollTopFor(viewport, message);
    if (Math.abs(top - viewport.scrollTop) <= 1 || corrections-- === 0) {
      stop();
      return;
    }
    viewport.scrollTo({ top, behavior: "instant" });
    still = 0;
    frame = requestAnimationFrame(check);
  };
  for (const type of USER_SCROLL_EVENTS) viewport.addEventListener(type, stop, { passive: true });
  viewport.scrollTo({ top: scrollTopFor(viewport, message), behavior });
  frame = requestAnimationFrame(check);
  return stop;
}

/** A rail of ticks beside the open chat, one per message the viewer sent; each jumps to its message. */
export function WebChatPromptNavigator({
  prompts,
  containerRef,
}: {
  prompts: WebChatPrompt[];
  containerRef: RefObject<HTMLElement | null>;
}) {
  const reducedMotion = usePrefersReducedMotion();
  const [activeId, setActiveId] = useState<string | undefined>(undefined);
  const ticks = useRef(new Map<string, HTMLButtonElement>());
  const stopScrolling = useRef<(() => void) | null>(null);
  const chosenId = useRef<string | null>(null);

  useEffect(() => () => stopScrolling.current?.(), []);

  useEffect(() => {
    const viewport = containerRef.current?.querySelector<HTMLElement>(VIEWPORT_SELECTOR);
    if (!viewport || prompts.length < MIN_PROMPTS) return;
    let frame = 0;
    const measure = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setActiveId(chosenId.current ?? promptInView(viewport, prompts)));
    };
    const release = () => {
      chosenId.current = null;
    };
    measure();
    viewport.addEventListener("scroll", measure, { passive: true });
    for (const type of USER_SCROLL_EVENTS) viewport.addEventListener(type, release, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      viewport.removeEventListener("scroll", measure);
      for (const type of USER_SCROLL_EVENTS) viewport.removeEventListener(type, release);
    };
  }, [containerRef, prompts]);

  if (prompts.length < MIN_PROMPTS) return null;
  const current = prompts.some((prompt) => prompt.id === activeId) ? activeId : prompts[0].id;

  const goTo = (id: string) => {
    const viewport = containerRef.current?.querySelector<HTMLElement>(VIEWPORT_SELECTOR);
    const message = viewport && messageIn(viewport, id);
    if (!viewport || !message) return;
    stopScrolling.current?.();
    chosenId.current = id;
    setActiveId(id);
    stopScrolling.current = scrollToMessage(viewport, message, reducedMotion ? "instant" : "smooth");
  };

  const moveFocus = (event: KeyboardEvent, index: number) => {
    const target = {
      ArrowUp: index - 1,
      ArrowDown: index + 1,
      Home: 0,
      End: prompts.length - 1,
    }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    const prompt = prompts[Math.max(0, Math.min(prompts.length - 1, target))];
    ticks.current.get(prompt.id)?.focus();
  };

  return (
    <nav
      aria-label="Your messages"
      className="absolute inset-y-0 left-3 z-10 hidden flex-col justify-center @3xl:flex"
    >
      <ol className="flex max-h-[70%] flex-col overflow-y-auto py-1 [scrollbar-width:none]">
        {prompts.map((prompt, index) => {
          const active = prompt.id === current;
          return (
            <li key={prompt.id}>
              <Tooltip>
                <TooltipTrigger asChild>
                  <button
                    ref={(element) => {
                      if (element) ticks.current.set(prompt.id, element);
                      else ticks.current.delete(prompt.id);
                    }}
                    type="button"
                    tabIndex={active ? 0 : -1}
                    aria-current={active ? "true" : undefined}
                    aria-label={`Go to your message: ${prompt.preview}`}
                    className="group flex h-4 w-7 items-center rounded-sm px-1 outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                    onClick={() => goTo(prompt.id)}
                    onKeyDown={(event) => moveFocus(event, index)}
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        "h-0.5 rounded-full transition-all motion-reduce:transition-none",
                        active
                          ? "w-5 bg-foreground"
                          : "w-3 bg-muted-foreground/40 group-hover:w-4 group-hover:bg-muted-foreground",
                      )}
                    />
                  </button>
                </TooltipTrigger>
                <TooltipContent side="right" sideOffset={6}>
                  <span className="line-clamp-4 whitespace-normal break-words">{prompt.preview}</span>
                </TooltipContent>
              </Tooltip>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
