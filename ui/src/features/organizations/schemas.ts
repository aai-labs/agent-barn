import { z } from "zod";

import { OrganizationTierSchema, TierEntitlementsSchema } from "@/features/tiers/schemas";

export const OrganizationSchema = z.object({
  id: z.string().uuid(),
  createdAt: z.string(),
  updatedAt: z.string(),
  name: z.string(),
  description: z.string().nullable().optional(),
  ownerEmail: z.string().nullable().optional(),
  ownerName: z.string().nullable().optional(),
  // Tolerate lightweight org views (e.g. the account/user-context memberships)
  // that don't carry the allowlist; the full org endpoint always sends it.
  allowedModels: z.array(z.string()).default([]),
  isTrial: z.boolean().default(false),
  // How many agents it may run, null for no limit; only the organization read carries it.
  agentLimit: z.number().int().nullable().optional(),
  // Whether it runs as many agents as that limit allows, counting ones a member can't see.
  agentLimitReached: z.boolean().optional(),
  // How many agents a trial may run; only the organization read carries it.
  trialAgentLimit: z.number().int().nullable().optional(),
  trialAgentLimitReached: z.boolean().optional(),
  // How many bots each of its agents may hold. The organization read gives the limit in
  // force; a create or update reads the organization's own, null when it follows the default.
  botLimit: z.number().int().nullable().optional(),
  // The tier it is on, null when it has none; only the organization read carries these three.
  tier: OrganizationTierSchema.nullable().optional(),
  entitlements: TierEntitlementsSchema.nullable().optional(),
  // Whether it already runs more than its tier covers.
  overTier: z.boolean().optional(),
  // When what it runs beyond its tier is held, unless its owner chooses first.
  tierHoldsDueAt: z.string().nullable().optional(),
});

export const OrganizationCreateSchema = z.object({
  name: z.string().min(3, { message: "Name must be at least 3 characters" }),
  description: z.string().optional(),
});

export const CreateOrganizationFormSchema = z.object({
  name: z.string().min(3, { message: "Name must be at least 3 characters" }),
  description: z.string().optional(),
});

export const OrganizationRoleSchema = z.enum(["ADMIN", "MEMBER", "OWNER"]);

export const OrganizationMemberSchema = z.object({
  userId: z.string().uuid(),
  email: z.string(),
  fullName: z.string().nullable().optional(),
  role: OrganizationRoleSchema,
  isPending: z.boolean(),
});

export const OrganizationMembersSchema = z.array(OrganizationMemberSchema);

export const MemberInviteResultSchema = z.object({
  member: OrganizationMemberSchema,
  // Always null: the link goes only to the invitee's inbox.
  inviteLink: z.string().nullable(),
});

export const InviteLinkResultSchema = z.object({
  // Always null: the link goes only to the invitee's inbox.
  inviteLink: z.string().nullable().optional(),
});

export const AddMemberFormSchema = z.object({
  email: z.string().email({ message: "Invalid email address" }),
  fullName: z.string().optional(),
  role: z.enum(["ADMIN", "MEMBER"]),
});

// Dedicated Platform View read models — kept separate from OrganizationSchema /
// OrganizationMemberSchema above since the platform detail endpoints return a
// different (Creator-identity-including) shape than the member-facing routes.
export const PlatformOrganizationSchema = z.object({
  id: z.string().uuid(),
  createdAt: z.string(),
  updatedAt: z.string(),
  name: z.string(),
  description: z.string().nullable().optional(),
  ownerUserId: z.string().uuid().nullable().optional(),
  ownerEmail: z.string().nullable().optional(),
  ownerName: z.string().nullable().optional(),
  creatorUserId: z.string().uuid().nullable().optional(),
  creatorEmail: z.string().nullable().optional(),
  creatorName: z.string().nullable().optional(),
  isTrial: z.boolean().default(false),
  // Platform-administered spend ceiling. Every organization has one; 0 is a real
  // zero allowance, so never coalesce it away.
  llmBudgetUsd: z.number().nullable().optional(),
  llmBudgetDuration: z.string().nullable().optional(),
  // The organization's own limit beneath the ceiling. Null follows the ceiling.
  llmOwnBudgetUsd: z.number().nullable().optional(),
  // The Agent sizes it may choose beyond the default, which is never listed. Empty: it cannot choose.
  agentSizeIds: z.array(z.string().uuid()).default([]),
  // Likewise the Agent storage sizes.
  agentStorageSizeIds: z.array(z.string().uuid()).default([]),
  // How many agents it may run: its own (null follows the default) and the one in
  // force (null for no limit). Only the single organization read carries the latter.
  agentLimit: z.number().int().nullable().optional(),
  agentLimitInForce: z.number().int().nullable().optional(),
  // How many bots each of its agents may hold: its own (null follows its tier's or the
  // default) and the one in force, which only the single organization read carries.
  botLimit: z.number().int().nullable().optional(),
  botLimitInForce: z.number().int().nullable().optional(),
  tierId: z.string().uuid().nullable().optional(),
  tierAssignedByPlatform: z.boolean().optional(),
  // Only the single organization read carries these two.
  tier: OrganizationTierSchema.nullable().optional(),
  overTier: z.boolean().optional(),
});

export const OrganizationLlmBudgetSchema = z.object({
  state: z.enum(["ok", "warning", "exhausted", "unknown"]),
  // The limit in force: the organization's own, else the ceiling.
  limitUsd: z.number(),
  ceilingUsd: z.number(),
  ownLimitUsd: z.number().nullable().optional(),
  window: z.string(),
  // Null means not yet observed. Never coalesce it to 0.
  spendUsd: z.number().nullable().optional(),
  renewsAt: z.string().nullable().optional(),
  canManage: z.boolean(),
});

export const AgentLlmCoverageSchema = z.object({
  agentId: z.string().uuid(),
  agentName: z.string(),
  status: z.enum(["enrolled", "unenrolled", "other_team", "unknown_key", "unreadable"]),
});

export const OrganizationLlmCoverageSchema = z.object({
  totalAgents: z.number().int().min(0),
  enrolledAgents: z.number().int().min(0),
  uncovered: z.array(AgentLlmCoverageSchema),
  newlyEnrolled: z.number().int().min(0),
  // Null means the proxy could not be read. Never coalesce it to 0 — "we don't
  // know" and "nothing spent" are different answers.
  spendUsd: z.number().nullable().optional(),
  renewsAt: z.string().nullable().optional(),
});

export const PaginatedPlatformOrganizationsSchema = z.object({
  page: z.number().int().min(1),
  pageSize: z.number().int().min(1),
  total: z.number().int().min(0),
  items: z.array(PlatformOrganizationSchema),
});

export const PlatformOrganizationMemberSchema = z.object({
  userId: z.string().uuid(),
  email: z.string(),
  fullName: z.string().nullable().optional(),
  role: OrganizationRoleSchema,
  isPending: z.boolean(),
});

export const PaginatedPlatformOrganizationMembersSchema = z.object({
  page: z.number().int().min(1),
  pageSize: z.number().int().min(1),
  total: z.number().int().min(0),
  items: z.array(PlatformOrganizationMemberSchema),
});

export type PlatformOrganization = z.infer<typeof PlatformOrganizationSchema>;
export type PaginatedPlatformOrganizations = z.infer<
  typeof PaginatedPlatformOrganizationsSchema
>;
export type PlatformOrganizationMember = z.infer<
  typeof PlatformOrganizationMemberSchema
>;
export type PaginatedPlatformOrganizationMembers = z.infer<
  typeof PaginatedPlatformOrganizationMembersSchema
>;

export type Organization = z.infer<typeof OrganizationSchema>;
export type OrganizationCreate = z.infer<typeof OrganizationCreateSchema>;
export type CreateOrganizationFormData = z.infer<typeof CreateOrganizationFormSchema>;
export type OrganizationRole = z.infer<typeof OrganizationRoleSchema>;
export type OrganizationMember = z.infer<typeof OrganizationMemberSchema>;
export type MemberInviteResult = z.infer<typeof MemberInviteResultSchema>;
export type InviteLinkResult = z.infer<typeof InviteLinkResultSchema>;
export type AddMemberFormData = z.infer<typeof AddMemberFormSchema>;

export const RenameOrganizationFormSchema = z.object({
  name: z.string().trim()
    .min(3, "Name must be at least 3 characters")
    .max(255, "Name must be at most 255 characters"),
});

export type RenameOrganizationFormData = z.infer<typeof RenameOrganizationFormSchema>;

export type AgentLlmCoverage = z.infer<typeof AgentLlmCoverageSchema>;
export type OrganizationLlmCoverage = z.infer<typeof OrganizationLlmCoverageSchema>;
export type OrganizationLlmBudget = z.infer<typeof OrganizationLlmBudgetSchema>;

export const OrganizationSettingsSchema = z.object({
  // How many agents an organization that isn't a trial may run, unless it has its own.
  defaultAgentLimit: z.number().int(),
  // How many bots each agent may hold, unless its organization or tier sets its own.
  defaultBotLimit: z.number().int(),
  updatedAt: z.string().nullable().optional(),
});

export type OrganizationSettings = z.infer<typeof OrganizationSettingsSchema>;
