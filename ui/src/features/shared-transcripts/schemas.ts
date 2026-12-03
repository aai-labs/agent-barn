import { z } from "zod";

export const SharedTranscriptSchema = z.object({
  id: z.string(),
  agentId: z.string(),
  title: z.string(),
  platformKey: z.string(),
  messageCount: z.number(),
  viewCount: z.number(),
  createdAt: z.string(),
  revokedAt: z.string().nullable(),
});
export type SharedTranscript = z.infer<typeof SharedTranscriptSchema>;

export const SharedTranscriptCreatedSchema = z.object({
  sharedTranscript: SharedTranscriptSchema,
  token: z.string(),
  path: z.string(),
});
export type SharedTranscriptCreated = z.infer<typeof SharedTranscriptCreatedSchema>;

export const SharedTranscriptPreviewSchema = z.object({
  messages: z.array(
    z.object({
      id: z.string(),
      fromAgent: z.boolean(),
      senderLabel: z.string(),
      content: z.string(),
      occurredAt: z.string(),
    }),
  ),
  hasEarlier: z.boolean(),
  maxMessages: z.number(),
  ownName: z.string().nullable(),
});
export type SharedTranscriptPreview = z.infer<typeof SharedTranscriptPreviewSchema>;
export type SharedTranscriptPreviewMessage = SharedTranscriptPreview["messages"][number];

export interface ShareSelection {
  threadId: string;
  firstMessageId: string;
  lastMessageId: string;
  excludedMessageIds: string[];
  title?: string;
  showOwnName: boolean;
}

export const SharedTranscriptAvailabilitySchema = z.object({
  available: z.boolean(),
});

/** The public read, fetched by the web app's server with no credentials. Its keys stay snake_case. */
export const PublicSharedTranscriptSchema = z.object({
  title: z.string(),
  agent_name: z.string(),
  platform_key: z.string(),
  shared_at: z.string(),
  messages: z.array(
    z.object({
      from_agent: z.boolean(),
      sender_label: z.string(),
      content: z.string(),
    }),
  ),
  show_signup_cta: z.boolean(),
});
export type PublicSharedTranscript = z.infer<typeof PublicSharedTranscriptSchema>;
