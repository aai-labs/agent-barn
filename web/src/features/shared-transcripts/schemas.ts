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

export const SharedTranscriptListItemSchema = SharedTranscriptSchema.extend({
  agentName: z.string(),
  // The Share Link's path, /s/{token}: everyone who sees a row may revoke it.
  path: z.string(),
  // TAKEN_DOWN: revoked by a Platform Administrator, so it can't be restored.
  status: z.enum(["LIVE", "REVOKED", "TAKEN_DOWN", "AGENT_DELETED"]),
  // Revoked, and this viewer may undo it: a sharer only their own revocation.
  canRestore: z.boolean(),
  sharedByDisplay: z.string(),
  sharedByMe: z.boolean(),
  // This viewer revoked it: a sharer who can't restore it has lost access to the Agent.
  revokedByMe: z.boolean(),
});
export type SharedTranscriptListItem = z.infer<typeof SharedTranscriptListItemSchema>;

export const SharedTranscriptPreviewSchema = z.object({
  messages: z.array(
    z.object({
      id: z.string(),
      fromAgent: z.boolean(),
      senderLabel: z.string(),
      content: z.string(),
      occurredAt: z.string(),
      // Conversations only: the same key for one person on every page, and their name
      // for the sharer's eyes. Neither is published.
      participant: z.string().nullable().optional(),
      senderName: z.string().nullable().optional(),
      // Conversations only: the message's thread, the same on every page, when that
      // thread has two or more messages.
      threadKey: z.string().nullable().optional(),
      // Conversations only: whether it starts its thread; the thread's other messages
      // show under it.
      threadRoot: z.boolean().optional(),
    }),
  ),
  hasEarlier: z.boolean(),
  // Conversations only: where the earlier page starts; null on the earliest page and on
  // a Web Chat preview, which comes whole.
  nextCursor: z.object({ beforeOccurredAt: z.string(), beforeId: z.string() }).nullable().optional(),
  maxMessages: z.number(),
  ownName: z.string().nullable(),
  // Live links already shared from this place, newest first, to copy again.
  shares: z.array(SharedTranscriptListItemSchema).default([]),
});
export type SharedTranscriptPreview = z.infer<typeof SharedTranscriptPreviewSchema>;
export type SharedTranscriptPreviewMessage = SharedTranscriptPreview["messages"][number];
export type SharedTranscriptPreviewCursor = NonNullable<SharedTranscriptPreview["nextCursor"]>;

/** Where a Shared Transcript is copied from. */
export type ShareSource =
  | { kind: "WEB_CHAT_THREAD"; threadId: string }
  /** A channel's or direct message's top-level messages, or with `threadRootId` one thread. */
  | { kind: "CONVERSATION"; connectionId: string; channelId: string; threadRootId?: string };

export interface ShareSelection {
  source: ShareSource;
  firstMessageId: string;
  lastMessageId: string;
  excludedMessageIds: string[];
  includedMessageIds: string[];
  title?: string;
  showOwnName: boolean;
  /** Conversations only: a label per person, keyed by their number in the share. */
  participantLabels?: Record<string, string>;
}

export const SharedTranscriptPageSchema = z.object({
  page: z.number(),
  pageSize: z.number(),
  total: z.number(),
  items: z.array(SharedTranscriptListItemSchema),
  // How many links each tab holds under the same search.
  liveCount: z.number(),
  revokedCount: z.number(),
});
/** The Shared chats tabs: links that open, and every other one. */
export type SharedTranscriptTab = "LIVE" | "REVOKED";
export type SharedTranscriptPage = z.infer<typeof SharedTranscriptPageSchema>;

/** A Platform Administrator's takedown: only enough to confirm which link it was. */
export const SharedTranscriptTakenDownSchema = z.object({
  title: z.string(),
  agentName: z.string(),
  organizationName: z.string(),
  alreadyRevoked: z.boolean(),
});
export type SharedTranscriptTakenDown = z.infer<typeof SharedTranscriptTakenDownSchema>;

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
      // The thread it belongs to, numbered from 1; null outside a thread.
      thread: z.number().int().nullable().optional(),
    }),
  ),
  show_signup_cta: z.boolean(),
});
export type PublicSharedTranscript = z.infer<typeof PublicSharedTranscriptSchema>;
