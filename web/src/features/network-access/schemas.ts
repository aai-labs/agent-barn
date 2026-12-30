import { z } from "zod";

export const NetworkAccessModeSchema = z.enum(["OFF", "WATCH"]);
export type NetworkAccessMode = z.infer<typeof NetworkAccessModeSchema>;

export const NetworkAccessSchema = z.object({
  mode: NetworkAccessModeSchema,
  canManage: z.boolean(),
  /** Running Agents that started in another mode. */
  agentsToRestart: z.array(z.object({ id: z.string(), name: z.string() })),
});
export type NetworkAccess = z.infer<typeof NetworkAccessSchema>;

export const NetworkDestinationSchema = z.object({
  agentId: z.string(),
  agentName: z.string(),
  host: z.string(),
  /** The integration that made the request, or null when the Agent connected itself. */
  provider: z.string().nullable(),
  route: z.enum(["PROXY", "GATEWAY"]),
  outcome: z.enum(["ALLOWED", "REFUSED"]),
  connections: z.number(),
  firstSeenAt: z.string(),
  lastSeenAt: z.string(),
});
export type NetworkDestination = z.infer<typeof NetworkDestinationSchema>;

export const NetworkDestinationsSchema = z.object({
  since: z.string(),
  /** Whether older destinations were left out because there are too many to list. */
  truncated: z.boolean(),
  items: z.array(NetworkDestinationSchema),
});
export type NetworkDestinations = z.infer<typeof NetworkDestinationsSchema>;
