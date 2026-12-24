import { z } from "zod";

/**
 * The pieces a route's `validateSearch` schema is built from. The address keeps plain text
 * (`?page=2&bots=a,b`, see `router.tsx`), so each piece reads both the text in the address
 * and the typed value a navigation passes. A value that does not fit is dropped, not an
 * error: an old or mistyped link still opens the page.
 */

/** Free text, absent when the address has none. */
export const text = z.string().optional().catch(undefined);

/** Free text that reads as `""` when the address has none. Strip `""` with `stripSearchParams`. */
export const textOrEmpty = z.string().default("").catch("");

/** One of a fixed set, absent when the address names none of them. */
export function oneOf<const T extends readonly string[]>(values: T) {
  return z.enum(values).optional().catch(undefined);
}

/** One of a fixed set, `fallback` when the address names none of them. */
export function oneOfOr<const T extends readonly string[]>(values: T, fallback: T[number]) {
  return z.enum(values).default(fallback).catch(fallback);
}

/** A 1-based page number. */
export const page = z.coerce.number().int().positive().default(1).catch(1);

/** A switch that is on only when the address says `true`. */
export const flag = z.union([z.boolean(), z.stringbool()]).default(false).catch(false);

/** A list of ids, written `a,b` in the address. */
export const idList = z
  .preprocess((value) => (typeof value === "string" ? value.split(",").filter(Boolean) : value), z.array(z.string()))
  .optional()
  .catch(undefined);
