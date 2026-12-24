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
  return Object.hasOwn(PLATFORM_LABELS, platformKey) ? PLATFORM_LABELS[platformKey] : "Chat";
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

/**
 * When a share was made, in the viewer's time zone: "Today", "Yesterday", "20 Nov" or
 * "20 Nov 2025", and "16:42". Links with the same default title differ only by this.
 */
export function shareMoment(isoDate: string, now: Date = new Date()): { day: string; time: string } {
  const at = new Date(isoDate);
  const time = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false }).format(at);
  const startOfDay = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  const daysAgo = Math.round((startOfDay(now) - startOfDay(at)) / 86_400_000);
  if (daysAgo === 0) return { day: "Today", time };
  if (daysAgo === 1) return { day: "Yesterday", time };
  const sameYear = at.getFullYear() === now.getFullYear();
  const day = new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    ...(sameYear ? {} : { year: "numeric" }),
  }).format(at);
  return { day, time };
}
