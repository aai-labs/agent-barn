import { z } from "zod";

import { WorkflowStoredDraftSchema } from "./schemas";

/** A pending proposal past its 30 minutes reads as LAPSED. */
export const PROPOSAL_STATES = [
  "PENDING",
  "CONFIRMED",
  "CANCELLED",
  "REPLACED",
  "LAPSED",
] as const;

/**
 * A workflow to create or a run to start that an Agent proposed in chat for the viewer. Nothing
 * happens until they confirm it themselves.
 */
export const WorkflowProposalSchema = z.object({
  id: z.uuid(),
  kind: z.enum(["create_workflow", "start_run"]),
  state: z.enum(PROPOSAL_STATES),
  agentId: z.uuid(),
  agentName: z.string(),
  createdAt: z.string(),
  expiresAt: z.string(),
  decidedAt: z.string().nullable(),
  confirmedIn: z.enum(["web", "slack"]).nullable(),
  /** The workflow to run, or the workflow created once confirmed. */
  workflowId: z.uuid().nullable(),
  versionId: z.uuid().nullable(),
  versionNumber: z.number().nullable(),
  name: z.string(),
  title: z.string().nullable(),
  /** A run's inputs, in the workflow's order. */
  inputs: z.array(
    z.object({
      key: z.string(),
      label: z.string(),
      type: z.string(),
      value: z.unknown(),
    }),
  ),
  /** A new workflow's steps and inputs. */
  draft: WorkflowStoredDraftSchema.nullable(),
  /** The run started once confirmed. */
  runId: z.uuid().nullable(),
  pagePath: z.string(),
});
export type WorkflowProposal = z.infer<typeof WorkflowProposalSchema>;
