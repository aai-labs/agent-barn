import { z } from "zod";

import { oneOfOr, text } from "@/shared/search";

import { DEFAULT_USAGE_RANGE, RESOURCE_USAGE_RANGE_VALUES } from "./utils";

/** The Platform's resource usage pages: the time range, and the Organization they are narrowed to. */
export const platformUsageSearch = z.object({
  range: oneOfOr(RESOURCE_USAGE_RANGE_VALUES, DEFAULT_USAGE_RANGE),
  // `orgName` rides with `orgId` so the picker can name the Organization before its list loads.
  orgId: text,
  orgName: text,
});

/** Left out of the address: pass to `stripSearchParams`. */
export const PLATFORM_USAGE_SEARCH_DEFAULTS = { range: DEFAULT_USAGE_RANGE } as const;
