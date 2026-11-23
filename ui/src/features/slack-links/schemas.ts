import { z } from "zod";

export const SlackLinkMethodSchema = z.enum(["EMAIL", "CODE"]);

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

/** A one-time code the Member sends to one of the Organization's Agents in Slack. */
export const SlackLinkCodeSchema = z.object({
  code: z.string(),
  expiresAt: z.string(),
});

export type SlackLinkMethod = z.infer<typeof SlackLinkMethodSchema>;
export type SlackLink = z.infer<typeof SlackLinkSchema>;
export type SlackLinkCode = z.infer<typeof SlackLinkCodeSchema>;
