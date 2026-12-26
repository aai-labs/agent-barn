import { flag, oneOf, oneOfOr, text, textOrEmpty } from "@/shared/search";

import { USAGE_PERIODS } from "./schemas";
import { BILLING_FILTERS } from "./utils";

/** The period every Usage page reads, kept in the address. */
export const usagePeriodSearch = {
  period: oneOfOr(USAGE_PERIODS, "month"),
  from: text,
  to: text,
};

/** The Organizations page's search and filters. */
export const usageOrganizationSearch = {
  org: textOrEmpty,
  billing: oneOf(BILLING_FILTERS),
  spent: flag,
};

/** The Users page's search and filter. */
export const usageUserSearch = {
  user: textOrEmpty,
  spent: flag,
};
