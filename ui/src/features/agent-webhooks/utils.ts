import type {
  AgentWebhook,
  WebhookAuthMode,
  WebhookDeliveryPlatform,
  WebhookDeliveryPlatformRead,
} from "./schemas";

export const AUTH_MODE_LABEL: Record<WebhookAuthMode, string> = {
  signed: "Signed (HMAC)",
  token: "Bearer token",
};

/** What the webhook's one credential is called in its mode. */
export const CREDENTIAL_LABEL: Record<WebhookAuthMode, string> = {
  signed: "Signing secret",
  token: "Token",
};

/** The credential that create and rotate return once, or null on any read. */
export function revealedCredential(webhook: AgentWebhook): string | null {
  return (
    (webhook.authMode === "token" ? webhook.token : webhook.signingSecret) ??
    null
  );
}

export const PLATFORM_LABEL: Record<WebhookDeliveryPlatform, string> = {
  slack: "Slack",
  discord: "Discord",
  telegram: "Telegram",
  teams: "Microsoft Teams",
};

/** Select value for "No channel post"; the API takes null. */
export const NO_CHANNEL_POST = "none";
export type DeliveryChoice = WebhookDeliveryPlatform | typeof NO_CHANNEL_POST;

export const NO_CHANNEL_POST_OPTION_LABEL =
  "None: the Agent replies through its own tools";

export function deliveryLabel(
  platform: WebhookDeliveryPlatform | null,
): string {
  return platform ? PLATFORM_LABEL[platform] : "No channel post";
}

export function deliveryChoice(
  platform: WebhookDeliveryPlatform | null,
): DeliveryChoice {
  return platform ?? NO_CHANNEL_POST;
}

export function deliveryPlatformOf(
  choice: DeliveryChoice,
): WebhookDeliveryPlatform | null {
  return choice === NO_CHANNEL_POST ? null : choice;
}

export function deliveryPlatformOptionLabel({
  key,
  displayName,
}: WebhookDeliveryPlatformRead): string {
  const platformLabel = PLATFORM_LABEL[key];
  const connectionLabel = displayName.trim();

  return connectionLabel.toLowerCase() === platformLabel.toLowerCase()
    ? platformLabel
    : `${platformLabel} · ${connectionLabel}`;
}
