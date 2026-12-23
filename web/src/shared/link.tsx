import { createLink, type LinkComponent, type LinkOptions } from "@tanstack/react-router";
import type { ComponentPropsWithRef } from "react";

type AnchorProps = Omit<ComponentPropsWithRef<"a">, "aria-current"> & {
  /** Marks the link as the page (or the section of it) the reader is on. */
  current?: boolean;
  "aria-current"?: ComponentPropsWithRef<"a">["aria-current"];
};

/**
 * The router marks a link `aria-current="page"` whenever the address is at or below the
 * link's. Here the caller says which link is current (`current`): a breadcrumb step and a
 * "back to" link point at a parent of the page and are not it, and a section's link is
 * current by rules of its own (the first visible section when the address names none).
 */
function Anchor({ current, "aria-current": _fromRouter, ...props }: AnchorProps) {
  // eslint-disable-next-line jsx-a11y/anchor-has-content -- the caller's children arrive in `props`
  return <a {...props} aria-current={current ? "page" : undefined} />;
}

const RouterLink = createLink(Anchor);

/**
 * The app's link: the router's `Link`, with typed `to`, `params` and `search`, loading the
 * target's code and data as the pointer arrives. Pass `current` to mark it as where the
 * reader is.
 */
export const Link: LinkComponent<typeof Anchor> = (props) => <RouterLink {...props} />;

/** Where a link or a navigation goes, for a prop or a model that carries one. Build it with `linkOptions`. */
export type LinkTarget = LinkOptions;
