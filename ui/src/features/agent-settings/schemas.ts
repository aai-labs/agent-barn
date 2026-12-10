import { z } from "zod";

export const AgentSettingsSchema = z.object({
  // The organization's own choice. Null means it follows the platform default.
  defaultModel: z.string().nullable(),
  // What the default resolves to right now, so the UI can name the model an
  // inheriting Agent will run without asking a second endpoint.
  effectiveDefaultModel: z.string(),
  defaultModelSource: z.enum(["organization", "platform"]),
  inheritingAgentCount: z.number(),
  overrideAgentCount: z.number(),
  // The organization's own default Agent spend limit. Null follows the platform's.
  defaultAgentLlmBudgetUsd: z.number().nullable(),
  // What an Agent without a limit of its own is held to right now.
  effectiveDefaultAgentLlmBudgetUsd: z.number(),
  budgetInheritingAgentCount: z.number(),
  budgetOverrideAgentCount: z.number(),
  canManageLlmBudget: z.boolean(),
  // Idle autostop: the organization's own choices (null follows the platform), and
  // what the sweep applies right now.
  idleAutostopEnabled: z.boolean().nullable(),
  idleAutostopDays: z.number().nullable(),
  effectiveIdleAutostopEnabled: z.boolean(),
  effectiveIdleAutostopDays: z.number(),
  // The platform's. While on, the organization can't turn it off or choose a window
  // longer than platformIdleAutostopDays.
  platformIdleAutostopEnabled: z.boolean(),
  platformIdleAutostopDays: z.number(),
  // Storage emails: the organization's own choice (null is on), and whether they go out.
  volumeAlertsEnabled: z.boolean().nullable().default(null),
  effectiveVolumeAlertsEnabled: z.boolean().default(true),
  updatedAt: z.string().nullable(),
});

export type AgentSettings = z.infer<typeof AgentSettingsSchema>;

// Each field is optional: an omitted setting is left untouched, null reverts it to
// the platform's.
export const AgentSettingsUpdateSchema = z.object({
  defaultModel: z.string().nullable().optional(),
  defaultAgentLlmBudgetUsd: z.number().nullable().optional(),
  idleAutostopEnabled: z.boolean().nullable().optional(),
  idleAutostopDays: z.number().nullable().optional(),
  volumeAlertsEnabled: z.boolean().nullable().optional(),
});

export type AgentSettingsUpdate = z.infer<typeof AgentSettingsUpdateSchema>;

export const PlatformDefaultModelSchema = z.object({
  model: z.string(),
  updatedAt: z.string().nullable().optional(),
});

export type PlatformDefaultModel = z.infer<typeof PlatformDefaultModelSchema>;

export const PlatformDefaultModelOptionsSchema = z.array(
  z.object({ value: z.string(), label: z.string(), connection: z.string() }),
);

export type PlatformDefaultModelOptions = z.infer<typeof PlatformDefaultModelOptionsSchema>;

export const PlatformIdleAutostopSchema = z.object({
  enabled: z.boolean(),
  // The longest window an organization may choose while on, and the window of one that
  // has not chosen.
  maxIdleDays: z.number(),
  updatedAt: z.string().nullable().optional(),
});

export type PlatformIdleAutostop = z.infer<typeof PlatformIdleAutostopSchema>;
