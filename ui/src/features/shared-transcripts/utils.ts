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
