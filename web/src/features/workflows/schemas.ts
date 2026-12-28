import { z } from "zod";

// The API counts Unicode code points; String.length counts UTF-16 units and
// would reject text the API accepts (an emoji is two units).
const limited = (empty: string, max: number) =>
  z
    .string()
    .trim()
    .min(1, empty)
    .refine((value) => [...value].length <= max, `Use ${max} characters or fewer`);

/**
 * Input limits apply while authoring. Saved snapshots are read back as stored,
 * so a limit mismatch can never hide a definition the API accepted.
 */
export const STEP_DECISIONS = ["approve", "request_changes", "reject"] as const;
const stepDecision = z.enum(STEP_DECISIONS);
export type StepDecision = z.infer<typeof stepDecision>;

function draftSchema(authoring: boolean) {
  const text = authoring ? limited("Enter a description", 4000) : z.string();
  const name = authoring ? limited("Enter a name", 200) : z.string();
  const step = z.object({
    id: authoring ? z.guid() : z.string(),
    // Agent steps are stored without a type; an Approval step waits for a person.
    type: z.enum(["agent", "approval"]).default("agent"),
    // What the person at an Approval step may decide; Approve is always among them.
    allowedDecisions: z.array(stepDecision).nullable().optional(),
    // Prompt first: the name derives from it (stepNameFromGoal), so a blank prompt
    // reports "Enter a description" rather than its derived name.
    goal: text,
    name,
    // Drafts opened before this field was removed can still contain an empty value.
    completionCriteria: z
      .string()
      .nullable()
      .transform((value) => (value?.trim() ? value : undefined))
      .optional(),
    // Only on versions saved before a step's output became part of its goal.
    artifactDescription: text.nullable().default(null),
    requiredCapabilities: z
      .array(z.enum(["reasoning", "business_action", "native_command"]))
      .min(1)
      .max(3)
      .default(["reasoning"]),
  });
  const input = z.object({
    // Description first: the label derives from it and the key from the label, so a
    // blank description reports "Enter a description" rather than either.
    description: text,
    label: name,
    // Derived from the label by inputKeyFromLabel; kept for saved snapshots.
    key: authoring ? z.string().regex(/^[a-z][a-z0-9_-]{0,63}$/, "Edit the input description") : z.string(),
    type: z.enum(["text", "number", "boolean", "file"]).default("text"),
    required: z.boolean().default(true),
  });
  return z.object({
    schemaVersion: z.literal(1).default(1),
    name,
    description: authoring
      ? z
          .string()
          .trim()
          .refine((value) => [...value].length <= 4000, "Use 4000 characters or fewer")
      : z.string(),
    steps: authoring ? z.array(step).min(1, "Add at least one step before saving").max(50) : z.array(step),
    inputs: (authoring ? z.array(input).max(30) : z.array(input)).default([]),
    reviewDestination: z.literal("web").default("web"),
  });
}
export const WorkflowDraftSchema = draftSchema(true).superRefine((draft, ctx) => {
  if (new Set(draft.steps.map((s) => s.id)).size !== draft.steps.length)
    ctx.addIssue({
      code: "custom",
      path: ["steps"],
      message: "Each step needs a unique id",
    });
  // Request changes reruns the step before an Approval step, so that step must be an Agent step.
  draft.steps.forEach((step, index) => {
    if (step.type !== "approval") return;
    const before = draft.steps[index - 1];
    if (!before || before.type === "approval")
      ctx.addIssue({
        code: "custom",
        path: ["steps", index, "goal"],
        message: before
          ? "An approval step can't follow another approval step; put an agent step between them"
          : "An approval step can't come first; it reviews the agent step before it",
      });
  });
  const firstWithKey = new Map<string, number>();
  draft.inputs.forEach(({ key }, index) => {
    const first = firstWithKey.get(key);
    if (first === undefined) firstWithKey.set(key, index);
    else if (key)
      ctx.addIssue({
        code: "custom",
        path: ["inputs", index, "description"],
        message: `Matches input ${first + 1} once case, accents and punctuation are ignored; start it differently`,
      });
  });
});
/** A draft as stored: read back as it was saved, without the editor's rules. */
export const WorkflowStoredDraftSchema = draftSchema(false);
export const WorkflowVersionSchema = z.object({
  id: z.uuid(),
  number: z.number().int().positive(),
  createdAt: z.string(),
  createdByUserId: z.uuid().nullable(),
  draft: WorkflowStoredDraftSchema,
});
/** Who gets approval requests: one chosen Slack user, or whoever started the run. */
export const APPROVAL_NOTICE_RECIPIENTS = ["slack_user", "run_initiator"] as const;
/**
 * Send approval requests: a Slack direct message when a command or an Approval step needs a
 * decision, linking to the run to decide there.
 */
export const ApprovalNoticeSchema = z.object({
  enabled: z.boolean(),
  platform: z.literal("slack"),
  /** Shown only to those who may change the workflow; others see whether it is on. */
  recipient: z
    .enum(APPROVAL_NOTICE_RECIPIENTS)
    .nullish()
    .transform((value) => value ?? "slack_user"),
  slackUserId: z.string().nullable().default(null),
  slackUserName: z.string().nullable().default(null),
  slackTeamId: z.string().nullable().default(null),
});
export const OFF_APPROVAL_NOTICE: ApprovalNotice = {
  enabled: false,
  platform: "slack",
  recipient: "slack_user",
  slackUserId: null,
  slackUserName: null,
  slackTeamId: null,
};
export const WorkflowSchema = z.object({
  id: z.uuid(),
  /** The Member who created it; absent once that Membership is removed. */
  createdBy: z
    .object({
      membershipId: z.uuid(),
      userId: z.uuid().nullable(),
      name: z.string().nullable(),
    })
    .nullable(),
  /** Preselected when a run starts; null when unset or not readable by the viewer. */
  defaultAgentId: z.uuid().nullable(),
  approvalNotice: ApprovalNoticeSchema.default(OFF_APPROVAL_NOTICE),
  revision: z.number().int().positive(),
  archivedAt: z.string().nullable(),
  version: WorkflowVersionSchema,
  allowedActions: z.array(z.enum(["save_version", "archive"])),
  executionAvailable: z.boolean(),
});
export const WorkflowSummarySchema = WorkflowSchema.extend({
  /** The default Agent's name, when the viewer can read that Agent. */
  defaultAgentName: z.string().nullable().optional(),
  /** Runs of this workflow the viewer can read. */
  runCount: z.number().int().nonnegative().default(0),
  version: z.object({
    id: z.uuid(),
    number: z.number().int().positive(),
    createdAt: z.string(),
    createdByUserId: z.uuid().nullable(),
    name: z.string(),
    description: z.string(),
    stepCount: z.number().int().nonnegative(),
    inputCount: z.number().int().nonnegative(),
  }),
});
export const WorkflowListSchema = z.object({
  items: z.array(WorkflowSummarySchema),
  total: z.number(),
  page: z.number(),
  pageSize: z.number(),
});
export const WorkflowCapabilitiesSchema = z.object({
  execution: z.boolean(),
  reviewDestinations: z.array(z.literal("web")),
});
export type WorkflowDraft = z.infer<typeof WorkflowDraftSchema>;
export type WorkflowStep = WorkflowDraft["steps"][number];
export type Workflow = z.infer<typeof WorkflowSchema>;
export type ApprovalNotice = z.infer<typeof ApprovalNoticeSchema>;
export type WorkflowSummary = z.infer<typeof WorkflowSummarySchema>;
export type WorkflowList = z.infer<typeof WorkflowListSchema>;
export type WorkflowVersion = z.infer<typeof WorkflowVersionSchema>;

export const WorkflowVersionListSchema = z.object({
  items: z.array(WorkflowVersionSchema),
  total: z.number(),
  page: z.number(),
  pageSize: z.number(),
});
export type WorkflowVersionList = z.infer<typeof WorkflowVersionListSchema>;
export type WorkflowCapabilities = z.infer<typeof WorkflowCapabilitiesSchema>;
