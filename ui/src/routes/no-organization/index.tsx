import { createFileRoute, redirect } from "@tanstack/react-router";

/** Old bookmarks resolve the current memberships, including the one-time backfill. */
export const Route = createFileRoute("/no-organization/")({
  beforeLoad: () => {
    throw redirect({ to: "/dashboard" });
  },
});
