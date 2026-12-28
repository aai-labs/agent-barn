import { oneOfOr, text } from "@/shared/search";

import { CostSortDirectionSchema } from "./schemas";

/** What a cost surface keeps in its address; each route adds the filters only it has. */
export const costSearch = {
  q: text,
  model: text,
  from: text,
  to: text,
  sort: oneOfOr(CostSortDirectionSchema.options, "newest_first"),
};

/** Left out of the address: pass to `stripSearchParams`. */
export const COST_SEARCH_DEFAULTS = { sort: "newest_first" } as const;
