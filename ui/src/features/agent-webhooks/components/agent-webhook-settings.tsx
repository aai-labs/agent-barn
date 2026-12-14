"use client";

import { useState } from "react";
import {
  ChevronRight,
  CircleAlert,
  Copy,
  Plus,
  Trash2,
  Webhook as WebhookIcon,
} from "lucide-react";
import { parseAsString, useQueryState } from "nuqs";
import { toast } from "sonner";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { Agent } from "@/features/agents/schemas";
import { AgentConfigurationSection } from "@/features/agents/components/agent-configuration-section";
import { TierLockedNote } from "@/features/tiers/components/tier-locked-note";
import { useTierEntitlements } from "@/features/tiers/hooks/use-tier-entitlements";

import {
  useAgentWebhookActions,
  useAgentWebhooks,
  useWebhookDeliveryPlatforms,
} from "../hooks/use-agent-webhooks";
import type {
  AgentWebhook,
  WebhookAuthMode,
  WebhookDeliveryPlatform,
} from "../schemas";
import {
  AUTH_MODE_LABEL,
  CREDENTIAL_LABEL,
  type DeliveryChoice,
  deliveryLabel,
  deliveryPlatformOf,
  deliveryPlatformOptionLabel,
  NO_CHANNEL_POST,
  NO_CHANNEL_POST_OPTION_LABEL,
  revealedCredential,
} from "../utils";
import { WebhookDetail } from "./webhook-detail";

export function curlExample(url: string, secret: string): string {
  const body = '{"prompt":"Say Hi!"}';
  return [
    `SECRET='${secret}'`,
    `BODY='${body}'`,
    "TIMESTAMP=$(date +%s)",
    `SIGNATURE="sha256=$(printf '%s.%s' "$TIMESTAMP" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | sed 's/^.* //')"`,
    "",
    `curl -X POST '${url}' \\`,
    `  -H 'X-AgentBarn-Webhook-Version: 1' \\`,
    `  -H "X-AgentBarn-Timestamp: $TIMESTAMP" \\`,
    `  -H "X-AgentBarn-Signature: $SIGNATURE" \\`,
    `  -H 'Content-Type: application/json' \\`,
    `  -d "$BODY"`,
  ].join("\n");
}

/** Token mode needs no signing step, so any tool that can set a header can call it. */
export function bearerCurlExample(url: string, token: string): string {
  return [
    `curl -X POST '${url}' \\`,
    `  -H 'X-AgentBarn-Webhook-Version: 1' \\`,
    `  -H 'Authorization: Bearer ${token}' \\`,
    `  -H 'Content-Type: application/json' \\`,
    `  -d '{"event_id":"example-1","prompt":"Say Hi!"}'`,
  ].join("\n");
}

export function CopyButton({ value, label }: { value: string; label: string }) {
  return (
    <button
      type="button"
      className="af-btn af-btn-sm"
      aria-label={label}
      onClick={() => {
        void navigator.clipboard.writeText(value);
        toast.success("Copied to clipboard");
      }}
    >
      <Copy size={13} />
    </button>
  );
}

export function PayloadHint({ authMode }: { authMode: WebhookAuthMode }) {
  if (authMode === "token")
    return (
      <p className="mt-2 text-xs text-[var(--ink-4)]">
        Send <code>Authorization: Bearer &lt;token&gt;</code> and{" "}
        <code>X-AgentBarn-Webhook-Version: 1</code>. The body needs{" "}
        <code>prompt</code>, up to 5,000 characters, and a unique{" "}
        <code>event_id</code>: it is required for this webhook, and a repeated{" "}
        <code>event_id</code> returns the original invocation instead of
        triggering the Agent again.
      </p>
    );
  return (
    <p className="mt-2 text-xs text-[var(--ink-4)]">
      Only <code>prompt</code> is required, up to 5,000 characters. Add an
      optional <code>event_id</code> to make caller retries safe: a repeated{" "}
      <code>event_id</code> returns the original invocation instead of
      triggering the Agent again.
    </p>
  );
}

type Reveal = { webhook: AgentWebhook; secret: string };

export function AgentWebhookSettings({
  agent,
  canEdit,
  canManageSecrets,
}: {
  agent: Agent;
  canEdit: boolean;
  /** Create, rotate, and remove issue or destroy a signing secret or token. */
  canManageSecrets: boolean;
}) {
  const webhooks = useAgentWebhooks(agent.id);
  const platforms = useWebhookDeliveryPlatforms(agent.id);
  const { createWebhook, retireWebhook } = useAgentWebhookActions();
  const { tier, hasFeature } = useTierEntitlements();
  const tierAllowsWebhooks = hasFeature("agent_webhooks");
  const [selectedId, setSelectedId] = useQueryState(
    "webhook",
    parseAsString.withOptions({ history: "replace", scroll: false }),
  );
  const [adding, setAdding] = useState(false);
  const [displayName, setDisplayName] = useState("");
  const [authMode, setAuthMode] = useState<WebhookAuthMode>("signed");
  const [delivery, setDelivery] = useState<DeliveryChoice | "">("");
  const [formError, setFormError] = useState<string | null>(null);
  const [retiring, setRetiring] = useState<AgentWebhook | null>(null);
  const [reveal, setReveal] = useState<Reveal | null>(null);

  const selected = selectedId
    ? (webhooks.data?.find((webhook) => webhook.id === selectedId) ?? null)
    : null;
  // Default to the first eligible channel, or to No channel post when none is.
  // A failed lookup proves nothing, so it leaves the choice to the user.
  const selectedDelivery: DeliveryChoice | "" =
    delivery ||
    (platforms.isPending || platforms.isError
      ? ""
      : (platforms.data?.[0]?.key ?? NO_CHANNEL_POST));

  async function addWebhook() {
    if (!selectedDelivery) return;
    try {
      const created = await createWebhook.mutateAsync({
        agentId: agent.id,
        displayName: displayName.trim(),
        authMode,
        deliveryPlatform: deliveryPlatformOf(selectedDelivery),
      });
      setAdding(false);
      setDisplayName("");
      setAuthMode("signed");
      setDelivery("");
      setFormError(null);
      const secret = revealedCredential(created);
      if (secret) setReveal({ webhook: created, secret });
      else void setSelectedId(created.id);
    } catch (error) {
      setFormError(
        error instanceof Error
          ? error.message
          : "Could not create the webhook.",
      );
    }
  }

  async function confirmRetire() {
    if (!retiring) return;
    try {
      await retireWebhook.mutateAsync({
        agentId: agent.id,
        webhookId: retiring.id,
        revision: retiring.revision,
      });
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : "Could not remove the webhook.",
      );
      return;
    }
    setRetiring(null);
    if (selectedId === retiring.id) void setSelectedId(null);
  }

  return (
    <>
      {reveal ? (
        <SecretReveal
          reveal={reveal}
          onAcknowledge={() => {
            void setSelectedId(reveal.webhook.id);
            setReveal(null);
          }}
        />
      ) : selected ? (
        <WebhookDetail
          agent={agent}
          webhook={selected}
          platforms={platforms.data ?? []}
          canEdit={canEdit}
          canManageSecrets={canManageSecrets}
          onBack={() => void setSelectedId(null)}
          onSecretRotated={(webhook, secret) => setReveal({ webhook, secret })}
          onRetire={() => setRetiring(selected)}
        />
      ) : (
        <AgentConfigurationSection
          title="Webhooks"
          description="URLs that submit one-shot jobs to this Agent, authenticated by a request signature or a bearer token. Results post to the selected native channel, or nowhere when the Agent replies through its own tools."
          footer={
            canManageSecrets && !adding ? (
              tierAllowsWebhooks ? (
                <button
                  type="button"
                  className="af-btn af-btn-primary"
                  onClick={() => setAdding(true)}
                >
                  <Plus size={14} /> Add webhook
                </button>
              ) : (
                <TierLockedNote tierName={tier?.name} what="agent webhooks" />
              )
            ) : undefined
          }
        >
          <div className="flex flex-col gap-3">
            {webhooks.isPending && (
              <p className="m-0 text-sm text-[var(--ink-3)]">
                Loading webhooks…
              </p>
            )}
            {webhooks.error && (
              <div
                className="flex items-center gap-2 text-sm text-[var(--err)]"
                role="alert"
              >
                <CircleAlert size={15} /> Could not load webhooks.
                <button
                  type="button"
                  className="af-btn af-btn-sm"
                  onClick={() => void webhooks.refetch()}
                >
                  Retry
                </button>
              </div>
            )}
            {!webhooks.isPending &&
              !webhooks.error &&
              webhooks.data?.length === 0 &&
              !adding && (
                <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-[var(--line-strong)] p-6 text-center">
                  <WebhookIcon size={20} className="text-[var(--ink-4)]" />
                  <p className="m-0 text-sm font-medium text-[var(--ink)]">
                    No webhooks yet
                  </p>
                  <p className="m-0 max-w-md text-sm text-[var(--ink-3)]">
                    Connect a CI job, Jira automation, or another machine. Each
                    webhook gets its own URL and its own signing secret or
                    token.
                  </p>
                </div>
              )}
            {webhooks.data?.map((webhook) => (
              <button
                key={webhook.id}
                type="button"
                className="af-card af-card-hover flex w-full items-center justify-between gap-3 p-4 text-left"
                onClick={() => void setSelectedId(webhook.id)}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <WebhookIcon
                      size={14}
                      className="text-[var(--accent-ink)]"
                    />
                    <span className="truncate font-medium text-[var(--ink)]">
                      {webhook.displayName}
                    </span>
                    <span className="text-xs text-[var(--ink-4)]">
                      {deliveryLabel(webhook.deliveryPlatform)} ·{" "}
                      {AUTH_MODE_LABEL[webhook.authMode]}
                    </span>
                  </div>
                  <div className="mt-1 truncate font-mono text-xs text-[var(--ink-4)]">
                    {webhook.webhookUrl}
                  </div>
                </div>
                <span className="text-xs text-[var(--ink-3)]">
                  {webhook.enabled ? "Enabled" : "Disabled"}
                </span>
                <ChevronRight size={16} className="text-[var(--ink-4)]" />
              </button>
            ))}
            {adding && (
              <CreateWebhookForm
                displayName={displayName}
                authMode={authMode}
                delivery={selectedDelivery}
                platforms={platforms.data ?? []}
                platformsLoading={platforms.isPending}
                platformsFailed={platforms.isError}
                onRetryPlatforms={() => void platforms.refetch()}
                error={formError}
                pending={createWebhook.isPending}
                onDisplayNameChange={setDisplayName}
                onAuthModeChange={setAuthMode}
                onDeliveryChange={setDelivery}
                onCancel={() => {
                  setAdding(false);
                  setFormError(null);
                }}
                onSubmit={() => void addWebhook()}
              />
            )}
          </div>
        </AgentConfigurationSection>
      )}

      <ConfirmationDialog
        open={retiring !== null}
        onOpenChange={(open) => !open && setRetiring(null)}
        title="Remove this webhook?"
        description={
          <>
            Removing <strong>{retiring?.displayName}</strong> immediately
            invalidates its URL.
          </>
        }
        confirmLabel="Remove webhook"
        pendingLabel="Removing…"
        variant="destructive"
        icon={<Trash2 size={18} />}
        isPending={retireWebhook.isPending}
        onConfirm={() => void confirmRetire()}
      />
    </>
  );
}

function CreateWebhookForm({
  displayName,
  authMode,
  delivery,
  platforms,
  platformsLoading,
  platformsFailed,
  onRetryPlatforms,
  error,
  pending,
  onDisplayNameChange,
  onAuthModeChange,
  onDeliveryChange,
  onCancel,
  onSubmit,
}: {
  displayName: string;
  authMode: WebhookAuthMode;
  delivery: DeliveryChoice | "";
  platforms: { key: WebhookDeliveryPlatform; displayName: string }[];
  platformsLoading: boolean;
  platformsFailed: boolean;
  onRetryPlatforms: () => void;
  error: string | null;
  pending: boolean;
  onDisplayNameChange: (value: string) => void;
  onAuthModeChange: (value: WebhookAuthMode) => void;
  onDeliveryChange: (value: DeliveryChoice) => void;
  onCancel: () => void;
  onSubmit: () => void;
}) {
  return (
    <div className="rounded-xl border border-[var(--line)] bg-[var(--bg-soft)] p-4">
      <label
        htmlFor="webhook-name"
        className="mb-1.5 block text-sm font-medium text-[var(--ink)]"
      >
        Webhook name
      </label>
      <input
        id="webhook-name"
        className="af-input w-full"
        value={displayName}
        onChange={(event) => onDisplayNameChange(event.target.value)}
        placeholder="CI pipeline"
        autoFocus
      />
      <label
        htmlFor="webhook-auth-mode"
        className="mb-1.5 mt-3 block text-sm font-medium text-[var(--ink)]"
      >
        Authentication
      </label>
      <Select
        value={authMode}
        onValueChange={(value) => onAuthModeChange(value as WebhookAuthMode)}
      >
        <SelectTrigger id="webhook-auth-mode" className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            <SelectItem value="signed">Signed (HMAC)</SelectItem>
            <SelectItem value="token">
              Bearer token (for tools that can&apos;t sign, e.g. Jira
              Automation)
            </SelectItem>
          </SelectGroup>
        </SelectContent>
      </Select>
      <p className="mt-2 text-xs text-[var(--ink-4)]">
        {authMode === "token"
          ? "The caller sends the token in every request, so anyone holding it can trigger this Agent until you rotate it. Each request must carry a unique event_id."
          : "The caller signs each request with the secret and the current time; the secret never travels with the request."}{" "}
        This can&apos;t be changed later.
      </p>
      <label
        htmlFor="webhook-platform"
        className="mb-1.5 mt-3 block text-sm font-medium text-[var(--ink)]"
      >
        Deliver results to
      </label>
      <Select
        value={delivery}
        onValueChange={(value) => onDeliveryChange(value as DeliveryChoice)}
        disabled={platformsLoading}
      >
        <SelectTrigger id="webhook-platform" className="w-full">
          <SelectValue
            placeholder={
              platformsLoading ? "Loading channels…" : "Choose a channel"
            }
          />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            {platforms.map((item) => (
              <SelectItem key={item.key} value={item.key}>
                {deliveryPlatformOptionLabel(item)}
              </SelectItem>
            ))}
            <SelectItem value={NO_CHANNEL_POST}>
              {NO_CHANNEL_POST_OPTION_LABEL}
            </SelectItem>
          </SelectGroup>
        </SelectContent>
      </Select>
      {platformsFailed && (
        <div
          className="mt-2 flex items-center gap-2 text-xs text-[var(--err)]"
          role="alert"
        >
          <CircleAlert size={14} aria-hidden="true" /> Could not load this
          Agent&apos;s channels.
          <button
            type="button"
            className="af-btn af-btn-sm"
            onClick={onRetryPlatforms}
          >
            Retry
          </button>
        </div>
      )}
      <DeliveryNote
        delivery={delivery}
        noEligibleChannel={
          !platformsLoading && !platformsFailed && platforms.length === 0
        }
      />
      {error && (
        <p className="mt-2 text-xs text-[var(--err)]" role="alert">
          {error}
        </p>
      )}
      <div className="mt-3 flex justify-end gap-2">
        <button type="button" className="af-btn" onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className="af-btn af-btn-primary"
          disabled={!displayName.trim() || !delivery || pending}
          onClick={onSubmit}
        >
          {pending ? "Creating…" : "Create webhook"}
        </button>
      </div>
    </div>
  );
}

/** What the delivery choice does; shared by the create form and the detail edit. */
export function DeliveryNote({
  delivery,
  noEligibleChannel = false,
}: {
  delivery: DeliveryChoice | "";
  noEligibleChannel?: boolean;
}) {
  if (delivery === NO_CHANNEL_POST)
    return (
      <p className="mt-2 text-xs text-[var(--ink-4)]">
        {noEligibleChannel &&
          "No Slack, Discord, Telegram, or Teams Connection with a default channel is enabled for this Agent. "}
        Nothing is posted to a chat channel; the Agent acts and replies through
        its own tools, such as its Jira integration. The Agent must be up to
        date before this works: if it shows an available update, update it
        first.
      </p>
    );
  return (
    <p className="mt-2 text-xs text-[var(--ink-4)]">
      The native runtime posts the final result to this platform&apos;s
      configured default channel.
    </p>
  );
}

function SecretReveal({
  reveal,
  onAcknowledge,
}: {
  reveal: Reveal;
  onAcknowledge: () => void;
}) {
  const url = reveal.webhook.webhookUrl ?? "";
  const authMode = reveal.webhook.authMode;
  const credentialLabel = CREDENTIAL_LABEL[authMode];
  const example =
    authMode === "token"
      ? bearerCurlExample(url, reveal.secret)
      : curlExample(url, reveal.secret);
  return (
    <AgentConfigurationSection
      title="Webhook secret"
      description="Shown once — copy it now."
      unstyled
    >
      <div className="af-card p-6">
        <h2 className="m-0 text-lg font-semibold text-[var(--ink)]">
          {credentialLabel} ready
        </h2>
        <p className="mt-1 text-sm text-[var(--ink-3)]">
          {authMode === "token"
            ? "This token cannot be viewed again. Store it in the calling system, hidden if it offers that (in Jira Automation, tick Hidden on the header)."
            : "This secret cannot be viewed again. Store it in the calling system."}
        </p>
        {[
          ["webhook-reveal-url", "Webhook URL", url],
          ["webhook-reveal-secret", credentialLabel, reveal.secret],
        ].map(([id, label, value]) => (
          <div className="mt-4" key={id}>
            <label
              htmlFor={id}
              className="mb-1.5 block text-sm font-medium text-[var(--ink)]"
            >
              {label}
            </label>
            <div className="flex gap-1.5">
              <input
                id={id}
                readOnly
                value={value}
                className="af-input flex-1 font-mono text-xs"
                onFocus={(event) => event.currentTarget.select()}
              />
              <CopyButton value={value} label={`Copy ${label.toLowerCase()}`} />
            </div>
          </div>
        ))}
        <div className="mt-5 flex items-center justify-between">
          <span className="text-sm font-medium">Try it</span>
          <CopyButton value={example} label="Copy example request" />
        </div>
        <pre className="mt-1 overflow-x-auto rounded-lg bg-[var(--bg-soft)] p-3 text-xs text-[var(--ink-2)]">
          {example}
        </pre>
        <PayloadHint authMode={authMode} />
        <div className="mt-6 flex justify-end">
          <button
            type="button"
            className="af-btn af-btn-primary"
            onClick={onAcknowledge}
          >
            {authMode === "token"
              ? "I've copied the token"
              : "I've copied the secret"}
          </button>
        </div>
      </div>
    </AgentConfigurationSection>
  );
}
