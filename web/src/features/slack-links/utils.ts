import type { SlackLink, SlackLinkMethod, SlackLinkRequest } from "./schemas";

/** How a person starts linking their Slack account: they ask one of the Organization's Agents in Slack. */
export const SLACK_LINK_ASK = "ask the Agent to link your Slack account";

const linkedDateFormatter = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

type SlackNames = Pick<SlackLink | SlackLinkRequest, "slackTeamId" | "slackTeamName" | "slackUserId" | "slackUserName">;

export function slackWorkspaceLabel(link: SlackNames): string {
  return link.slackTeamName || link.slackTeamId;
}

export function slackUserLabel(link: SlackNames): string {
  return link.slackUserName || link.slackUserId;
}

export function slackLinkMethodLabel(method: SlackLinkMethod): string {
  return method === "EMAIL" ? "Linked by email" : "Linked from Slack";
}

export function formatLinkedDate(value: string): string {
  return linkedDateFormatter.format(new Date(value));
}
