import { z } from "zod";

export const SensitivitySchema = z.enum(["LOW", "NORMAL", "HIGH"]);
export type Sensitivity = z.infer<typeof SensitivitySchema>;

export const RateSignalSchema = z.enum([
  "LLM_TOKENS_PER_HOUR",
  "LLM_CALLS_PER_HOUR",
  "TOOL_CALLS_PER_HOUR",
  "TOOL_ERROR_RATE",
  "LLM_ERROR_RATE",
  "WRITES_PER_HOUR",
]);
export type RateSignal = z.infer<typeof RateSignalSchema>;

export const AnomalySignalSchema = z.enum([
  ...RateSignalSchema.options,
  "LLM_TOKENS_CAP",
  "LLM_CALLS_CAP",
  "NEW_TOOL",
  "NEW_INTEGRATION",
  "NEW_INTEGRATION_ACTION",
  "NEW_DESTINATION",
  "RISKY_ACTIVITY",
]);
export type AnomalySignal = z.infer<typeof AnomalySignalSchema>;

export const PlatformAnomalySettingsSchema = z.object({
  enabled: z.boolean(),
  updatedAt: z.string().nullable().optional(),
});
export type PlatformAnomalySettings = z.infer<typeof PlatformAnomalySettingsSchema>;

export const AnomalyDetectionSettingsSchema = z.object({
  /** Whether a Platform Administrator has the checks on. Off hides unusual activity. */
  platformEnabled: z.boolean(),
  enabled: z.boolean(),
  /** Whether the Organization's tier includes the checks. Without it nothing is checked. */
  tierAllows: z.boolean(),
  alertsEnabled: z.boolean(),
  canManage: z.boolean(),
  updatedAt: z.string().nullable(),
});
export type AnomalyDetectionSettings = z.infer<typeof AnomalyDetectionSettingsSchema>;
/** Either setting, or both; one left out stays as it is. */
export type AnomalyDetectionChange = Partial<Pick<AnomalyDetectionSettings, "enabled" | "alertsEnabled">>;

export const AnomalyCategorySchema = z.enum([
  "RUNAWAY_LOOP",
  "FAILING_DEPENDENCY",
  "MORE_WORK",
  "NEW_CAPABILITY",
  "RISKY_ACTION",
  "DATA_LEAK",
  "PROMPT_INJECTION",
  "ORDINARY_WORK",
  "OTHER",
]);
export type AnomalyCategory = z.infer<typeof AnomalyCategorySchema>;

export const AnomalySeveritySchema = z.enum(["LOW", "MEDIUM", "HIGH", "CRITICAL"]);
export type AnomalySeverity = z.infer<typeof AnomalySeveritySchema>;

export const AnomalyClassificationSchema = z.object({
  category: AnomalyCategorySchema,
  severity: AnomalySeveritySchema,
  // How likely the activity is really unusual for the Agent, rather than noise.
  unusualProbability: z.number().nullable(),
});
export type AnomalyClassification = z.infer<typeof AnomalyClassificationSchema>;

export const ResolutionOutcomeSchema = z.enum(["EXPECTED", "PROBLEM"]);
export type ResolutionOutcome = z.infer<typeof ResolutionOutcomeSchema>;

/** Who acknowledged an item, when, and their note. `by` is null for a removed account. */
export const AnomalyAcknowledgementSchema = z.object({
  by: z.string().nullable(),
  at: z.string(),
  note: z.string().nullable(),
});
export type AnomalyAcknowledgement = z.infer<typeof AnomalyAcknowledgementSchema>;

export const AnomalyResolutionSchema = AnomalyAcknowledgementSchema.extend({ outcome: ResolutionOutcomeSchema });
export type AnomalyResolution = z.infer<typeof AnomalyResolutionSchema>;

export const ActivityKindSchema = z.enum(["TOOL_CALL", "INBOUND_MESSAGE", "OUTBOUND_MESSAGE"]);
export type ActivityKind = z.infer<typeof ActivityKindSchema>;

/** The tool call or message risky activity was, with secrets masked. */
export const AnomalyActivitySchema = z.object({
  kind: ActivityKindSchema,
  id: z.string(),
  excerpt: z.string(),
});
export type AnomalyActivity = z.infer<typeof AnomalyActivitySchema>;

/** A message that came before flagged activity, with secrets masked. */
export const EarlierMessageSchema = z.object({
  direction: z.enum(["INBOUND", "OUTBOUND"]),
  occurredAt: z.string(),
  text: z.string(),
});
export type EarlierMessage = z.infer<typeof EarlierMessageSchema>;

/** The tool call or message risky activity was, or the tool call that first used what a
 * first use names, in full while it is still stored. */
export const AnomalyActivityDetailSchema = z.object({
  kind: ActivityKindSchema,
  // Null for a first use whose tool call is gone.
  excerpt: z.string().nullable(),
  // False once the tool call or message is gone: only the excerpt is left.
  available: z.boolean(),
  occurredAt: z.string().nullish(),
  toolName: z.string().nullish(),
  status: z.enum(["PENDING", "SUCCESS", "ERROR"]).nullish(),
  arguments: z.string().nullish(),
  result: z.string().nullish(),
  text: z.string().nullish(),
  earlierMessages: z.array(EarlierMessageSchema),
});
export type AnomalyActivityDetail = z.infer<typeof AnomalyActivityDetailSchema>;

export const AnomalySchema = z.object({
  id: z.string(),
  signal: AnomalySignalSchema,
  // The tool, integration, action or host a first use names; null for rates.
  subject: z.string().nullable(),
  observedValue: z.number(),
  usualValue: z.number().nullable(),
  threshold: z.number().nullable(),
  startedAt: z.string(),
  lastObservedAt: z.string(),
  // Null while the deviation is still going on.
  endedAt: z.string().nullable(),
  classificationState: z.enum(["STATISTICS_ONLY", "CLASSIFIED"]),
  classification: AnomalyClassificationSchema.nullable(),
  acknowledgement: AnomalyAcknowledgementSchema.nullable(),
  resolution: AnomalyResolutionSchema.nullable(),
  // Only for RISKY_ACTIVITY.
  activity: AnomalyActivitySchema.nullish(),
});
export type Anomaly = z.infer<typeof AnomalySchema>;

export const AnomalyPageSchema = z.object({
  page: z.number(),
  pageSize: z.number(),
  total: z.number(),
  items: z.array(AnomalySchema),
});
export type AnomalyPage = z.infer<typeof AnomalyPageSchema>;

export const ReviewStatusSchema = z.enum(["NEW", "ACKNOWLEDGED", "RESOLVED"]);
export type ReviewStatus = z.infer<typeof ReviewStatusSchema>;

/** An item in the Organization's list, which mixes its Agents. */
export const OrganizationAnomalySchema = AnomalySchema.extend({ agentId: z.string(), agentName: z.string() });
export type OrganizationAnomaly = z.infer<typeof OrganizationAnomalySchema>;

export const OrganizationAnomalyPageSchema = AnomalyPageSchema.extend({ items: z.array(OrganizationAnomalySchema) });
export type OrganizationAnomalyPage = z.infer<typeof OrganizationAnomalyPageSchema>;

export const AnomalyOverrideSchema = z.object({
  sensitivity: SensitivitySchema,
  maxLlmTokensPerHour: z.number().nullable(),
  maxLlmCallsPerHour: z.number().nullable(),
});
export type AnomalyOverride = z.infer<typeof AnomalyOverrideSchema>;

export const NormalBehaviourSchema = z.object({
  detectionEnabled: z.boolean(),
  enoughHistory: z.boolean(),
  activeDays: z.number(),
  rates: z.array(
    z.object({
      signal: RateSignalSchema,
      usual: z.number(),
      threshold: z.number(),
      activeHours: z.number(),
    }),
  ),
  tools: z.array(z.string()),
  integrations: z.array(z.string()),
  integrationActions: z.array(z.string()),
  destinations: z.array(z.string()),
  override: AnomalyOverrideSchema,
  canManage: z.boolean(),
});
export type NormalBehaviour = z.infer<typeof NormalBehaviourSchema>;
