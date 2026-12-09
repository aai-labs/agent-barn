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
