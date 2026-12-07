"use client";

import { useEffect, useState } from "react";

import { usePrefersReducedMotion } from "./use-prefers-reduced-motion";

const TYPING_STEP_MS = 35;

interface Typing {
  characters: string[];
  length: number;
}

/** The text as shown: typed in a character at a time whenever it changes after the first render. */
export function useTypedText(text: string): string {
  const reducedMotion = usePrefersReducedMotion();
  const [current, setCurrent] = useState(text);
  const [typing, setTyping] = useState<Typing | null>(null);

  if (current !== text) {
    setCurrent(text);
    setTyping(reducedMotion ? null : { characters: Array.from(text), length: 0 });
  }

  useEffect(() => {
    if (typing === null) return;
    const timer = window.setTimeout(() => {
      setTyping((state) => {
        if (state !== typing) return state;
        return state.length + 1 >= state.characters.length ? null : { ...state, length: state.length + 1 };
      });
    }, TYPING_STEP_MS);
    return () => window.clearTimeout(timer);
  }, [typing]);

  return typing === null ? text : typing.characters.slice(0, typing.length).join("");
}
