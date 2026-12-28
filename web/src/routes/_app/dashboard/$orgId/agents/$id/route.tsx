import { createFileRoute } from "@tanstack/react-router";

// An Agent read under one Organization is cached under that Organization (`agentsKey.agent`),
// so an address that names another Organization for it asks that one afresh.
export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id")({});
