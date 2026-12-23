import { createFileRoute } from "@tanstack/react-router";

import { organizationQuery } from "@/features/organizations/hooks/use-organization";
import { warm } from "@/shared/query-client";

/** Every Organization page reads the Organization: start that read with the page's code. */
export const Route = createFileRoute("/_app/dashboard/$orgId")({
  loader: ({ context, params }) => warm(context.queryClient, organizationQuery(params.orgId)),
});
