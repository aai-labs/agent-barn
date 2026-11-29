import type { SlackLink, SlackLinkMethod, SlackLinkRequest } from "./schemas";

/** What a person types to any of the Organization's Agents in Slack to link their Slack account. */
export const SLACK_LINK_COMMAND = "/agentbarn link";

const linkedDateFormatter = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

type SlackNames = Pick<SlackLink | SlackLinkRequest, "slackTeamId" | "slackTeamName" | "slackUserId" | "slackUserName">;

export function slackWorkspaceLabel(link: SlackNames): string {
  return link.slackTeamName || link.slackTeamId;
}

export function slackUserLabel(link: SlackNames): string {
  return link.slackUserName || link.slackUserId;
}

export function slackLinkMethodLabel(method: SlackLinkMethod): string {
  return method === "EMAIL" ? "Linked by email" : `Linked with ${SLACK_LINK_COMMAND}`;
}

export function formatLinkedDate(value: string): string {
  return linkedDateFormatter.format(new Date(value));
}
