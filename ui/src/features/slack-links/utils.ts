import type { SlackLink, SlackLinkMethod } from "./schemas";

const linkedDateFormatter = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

export function slackWorkspaceLabel(link: SlackLink): string {
  return link.slackTeamName || link.slackTeamId;
}

export function slackUserLabel(link: SlackLink): string {
  return link.slackUserName || link.slackUserId;
}

export function slackLinkMethodLabel(method: SlackLinkMethod): string {
  return method === "EMAIL" ? "Linked by email" : "Linked with a code";
}

export function formatLinkedDate(value: string): string {
  return linkedDateFormatter.format(new Date(value));
}

/** Seconds as m:ss, such as 9:05. */
export function formatCountdown(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}
