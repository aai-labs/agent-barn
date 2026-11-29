import { z } from "zod";

export const SlackLinkMethodSchema = z.enum(["EMAIL", "COMMAND"]);

/** One of the signed-in Member's Slack users, linked to their Membership in one Organization. */
export const SlackLinkSchema = z.object({
  id: z.string(),
  slackTeamId: z.string(),
  slackTeamName: z.string().nullable(),
  slackUserId: z.string(),
  slackUserName: z.string().nullable(),
  method: SlackLinkMethodSchema,
  createdAt: z.string(),
});

export const SlackLinkListSchema = z.array(SlackLinkSchema);

/** The Slack user a link Agent Barn sent in Slack would make the signed-in Member. */
export const SlackLinkRequestSchema = z.object({
  slackTeamId: z.string(),
  slackTeamName: z.string().nullable(),
  slackUserId: z.string(),
  slackUserName: z.string().nullable(),
  expiresAt: z.string(),
});

export type SlackLinkMethod = z.infer<typeof SlackLinkMethodSchema>;
export type SlackLink = z.infer<typeof SlackLinkSchema>;
export type SlackLinkRequest = z.infer<typeof SlackLinkRequestSchema>;
