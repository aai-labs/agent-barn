const PLATFORM_LABELS: Record<string, string> = {
  web: "Web Chat",
  slack: "Slack",
  teams: "Microsoft Teams",
  telegram: "Telegram",
  agentbarn_telegram: "Telegram",
  discord: "Discord",
  whatsapp: "WhatsApp",
  email: "Email",
};

export function platformLabel(platformKey: string): string {
  return PLATFORM_LABELS[platformKey] ?? "Chat";
}

/** "3 December 2026", the same for every visitor. */
export function formatShareDate(isoDate: string): string {
  return new Intl.DateTimeFormat("en-GB", { dateStyle: "long", timeZone: "UTC" }).format(new Date(isoDate));
}

const DEFAULT_TITLE_LENGTH = 80;

/** The title the server gives a share without one: the first message, collapsed and shortened. */
export function defaultTitle(firstContent: string): string {
  const collapsed = firstContent.split(/\s+/).filter(Boolean).join(" ");
  return collapsed.length > DEFAULT_TITLE_LENGTH ? `${collapsed.slice(0, DEFAULT_TITLE_LENGTH).trimEnd()}…` : collapsed;
}
