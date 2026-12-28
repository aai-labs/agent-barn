import { z } from "zod";

/** One size in the Agent Storage Size catalog, in bytes as the API keeps it (always whole GiB). */
export const AgentStorageSizeSchema = z.object({
  id: z.string().uuid(),
  name: z.string(),
  storageBytes: z.number().int(),
  enabled: z.boolean(),
  isDefault: z.boolean(),
  sortOrder: z.number().int(),
  createdAt: z.string(),
  updatedAt: z.string(),
  /** Live Agents whose stored storage size this is; one Organization's when read for one. */
  agentCount: z.number().int(),
  /** On the default only: live Agents that follow it. */
  followingAgentCount: z.number().int(),
});
export type AgentStorageSize = z.infer<typeof AgentStorageSizeSchema>;

export const AgentStorageSizeListSchema = z.array(AgentStorageSizeSchema);

export type AgentStorageSizeValues = Pick<AgentStorageSize, "name" | "storageBytes">;

export type AgentStorageSizeCreate = AgentStorageSizeValues & { enabled?: boolean };

/** A partial edit; `isDefault` only ever true, since another size becoming the default is how one stops being it. */
export type AgentStorageSizeUpdate = Partial<
  AgentStorageSizeValues & { enabled: boolean; isDefault: true; sortOrder: number }
>;

/** A storage size as an Organization sees it, on an Agent and in what it may choose. */
export const AgentStorageSizeOptionSchema = z.object({
  id: z.string().uuid(),
  name: z.string(),
  storageBytes: z.number().int(),
  isDefault: z.boolean(),
});
export type AgentStorageSizeOption = z.infer<typeof AgentStorageSizeOptionSchema>;

/** What an Organization's Agents may be given: the default first. `canChoose` is false when that is all. */
export const OrganizationAgentStorageSizesSchema = z.object({
  canChoose: z.boolean(),
  sizes: z.array(AgentStorageSizeOptionSchema),
  /** Whether the platform's storage holds an Agent to its size; when false it can store more. */
  sizesEnforced: z.boolean().default(false),
});
export type OrganizationAgentStorageSizes = z.infer<typeof OrganizationAgentStorageSizesSchema>;

/** Whether the platform's storage holds each Agent to its storage size. */
export const AgentStorageEnforcementSchema = z.object({ sizesEnforced: z.boolean() });
export type AgentStorageEnforcement = z.infer<typeof AgentStorageEnforcementSchema>;

/**
 * A move of an Agent's files to storage of another size, as the Agent reads it: running,
 * interrupted (it has to be finished before anything else can be done with the Agent), or how
 * the last one ended. Null on an Agent that never moved.
 */
export const AgentStorageMoveSchema = z.object({
  inProgress: z.boolean(),
  interrupted: z.boolean(),
  step: z.enum(["CAPTURING", "REPLACING", "RESTORING", "STARTING", "RECOVERING"]).nullish(),
  outcome: z.enum(["SUCCEEDED", "NOT_STOPPED", "BACKUP_FAILED", "TOO_LARGE", "MOVE_FAILED"]).nullish(),
  /** The size it is moving to, while it runs or is interrupted. */
  targetStorageSize: AgentStorageSizeOptionSchema.nullish(),
  restorePointId: z.string().uuid().nullish(),
  failureReason: z.string().nullish(),
});
export type AgentStorageMove = z.infer<typeof AgentStorageMoveSchema>;
