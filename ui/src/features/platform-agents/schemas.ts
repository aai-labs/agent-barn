import { z } from "zod";

import { AgentSizeOptionSchema } from "@/features/agent-sizes/schemas";
import { AgentStorageMoveSchema, AgentStorageSizeOptionSchema } from "@/features/agent-storage-sizes/schemas";

/**
 * One Agent on the Platform Agents page: identity, lifecycle and the size it runs on, as
 * Platform Oversight Data. Never its configuration.
 */
/** A Bot named on its Parent Agent's row; it runs in that Agent's pod. */
export const PlatformBotSchema = z.object({
  id: z.string().uuid(),
  name: z.string(),
  status: z.string(),
});
export type PlatformBot = z.infer<typeof PlatformBotSchema>;

export const PlatformAgentSchema = z.object({
  id: z.string().uuid(),
  name: z.string(),
  status: z.string(),
  agentType: z.string(),
  createdAt: z.string(),
  organizationId: z.string().uuid(),
  organizationName: z.string(),
  /** The stored size; null follows the platform default. */
  agentSizeId: z.string().uuid().nullable(),
  /** The size it would start on now. */
  agentSize: AgentSizeOptionSchema,
  /** A Platform Administrator set the size; its Organization cannot change it. */
  agentSizeSetByPlatform: z.boolean(),
  /** A running Agent's pod started on other resources; a restart applies the size. */
  pendingSize: z.boolean(),
  /** The stored storage size; null follows the platform default. */
  agentStorageSizeId: z.string().uuid().nullable().default(null),
  /** The storage size it gets now. */
  agentStorageSize: AgentStorageSizeOptionSchema.nullable().default(null),
  /** A Platform Administrator set the storage size; its Organization cannot change it. */
  agentStorageSizeSetByPlatform: z.boolean().default(false),
  /** What its volume asks for, as last read; null until it has started. */
  provisionedStorageBytes: z.number().int().nullable().default(null),
  /** A move of its files to another storage size: running, interrupted, or how the last one ended. */
  storageMove: AgentStorageMoveSchema.nullish(),
  /** Its live Bots in slot order. They run in its pod, so its size, storage and restart are theirs too. */
  bots: z.array(PlatformBotSchema).default([]),
});
export type PlatformAgent = z.infer<typeof PlatformAgentSchema>;

export const PaginatedPlatformAgentsSchema = z.object({
  page: z.number().int().min(1),
  pageSize: z.number().int().min(1),
  total: z.number().int().min(0),
  items: z.array(PlatformAgentSchema),
});
export type PaginatedPlatformAgents = z.infer<typeof PaginatedPlatformAgentsSchema>;
