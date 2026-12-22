import { useId, useState, type ReactNode } from "react";
import { Link } from "@/shared/navigation";
import { Loader2 } from "lucide-react";
import { parseAsStringEnum, useQueryState } from "nuqs";

import { AppErrorState } from "@/components/app-error-state";
import { Badge } from "@/components/badge";
import { SettingsErrorText } from "@/components/settings/settings-error-text";
import { SettingsSection } from "@/components/settings/settings-section";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { Agent } from "@/features/agents/schemas";
import { Fact } from "@/features/spend-limits/components/fact";
import { TaskFilterSelect } from "@/features/tasks/components/task-filter-select";
import { useTierEntitlements } from "@/features/tiers/hooks/use-tier-entitlements";
import { formatDate } from "@/shared/date";

import { useAgentAnomalies, useAgentNormalBehaviour, useUpdateAnomalyOverride } from "../hooks/use-agent-anomalies";
import { useAnomalyDetection } from "../hooks/use-anomaly-detection";
import type { Anomaly, NormalBehaviour, Sensitivity } from "../schemas";
import {
  BASELINE_DAYS,
  CATEGORY_LABELS,
  MIN_ACTIVE_DAYS,
  REVIEW_FILTERS,
  REVIEW_PARAM_CHOICES,
  SENSITIVITY_HINTS,
  SENSITIVITY_LABELS,
  SEVERITY_BADGES,
  SEVERITY_LABELS,
  ACTIVITY_LABELS,
  SIGNAL_LABELS,
  formatSignalValue,
  isFirstUse,
  isProbablyFine,
  paramFromReview,
  parseCap,
  reviewFromParam,
} from "../utils";
import { ActivityDetails } from "./activity-details";
import { AnomalyAlert, errorMessage } from "./anomaly-alert";
import { ReviewActions, ReviewHistory } from "./anomaly-review";
import { QuarantineBanner } from "./quarantine-banner";

const DESTINATIONS_NOTE = "Destinations are the web addresses seen in tool calls.";

function Muted({ children }: { children: React.ReactNode }) {
  return (
    <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
      {children}
    </p>
  );
}

export function AnomalyRow({
  anomaly,
  agentId,
  canReview,
  agentLink,
}: {
  anomaly: Anomaly;
  agentId: string;
  canReview: boolean;
  /** Shown where items of several Agents are listed together. */
  agentLink?: React.ReactNode;
}) {
  const firstUse = isFirstUse(anomaly.signal);
  const activity = anomaly.activity ?? null;
  // Risky activity, and a first use recorded before first uses stopped being flagged,
  // are moments, not stretches of time.
  const moment = firstUse || activity !== null;
  const ongoing = anomaly.endedAt === null;
  return (
    <li data-testid="anomaly" className="border-t px-5 py-3.5 first:border-t-0" style={{ borderColor: "var(--line)" }}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[0.92rem] font-medium" style={{ color: "var(--ink)" }}>
          {activity ? ACTIVITY_LABELS[activity.kind] : SIGNAL_LABELS[anomaly.signal]}
        </span>
        {anomaly.subject && !activity && (
          <span className="font-mono text-[0.84rem]" style={{ color: "var(--ink-2)" }}>
            {anomaly.subject}
          </span>
        )}
        {!moment && <Badge variant={ongoing ? "warn" : "neutral"}>{ongoing ? "Ongoing" : "Ended"}</Badge>}
        {anomaly.resolution ? (
          <Badge variant="ok">Resolved</Badge>
        ) : (
          anomaly.acknowledgement && <Badge variant="neutral">Acknowledged</Badge>
        )}
      </div>
      {agentLink}
      {activity && (
        <pre
          data-testid="activity-excerpt"
          className="mt-1.5 overflow-hidden rounded-md px-3 py-2 font-mono text-[0.8rem] break-words whitespace-pre-wrap"
          style={{ background: "var(--bg-soft)", color: "var(--ink-2)" }}
        >
          {activity.excerpt}
        </pre>
      )}
      {anomaly.classification && (
        <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-2)" }}>
          <span>{CATEGORY_LABELS[anomaly.classification.category]}</span>
          <Badge variant={SEVERITY_BADGES[anomaly.classification.severity]}>
            {SEVERITY_LABELS[anomaly.classification.severity]}
          </Badge>
          {isProbablyFine(anomaly.classification.unusualProbability) && <Badge variant="ok">Probably fine</Badge>}
        </div>
      )}
      <div className="mt-1 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
        {activity
          ? formatDate(anomaly.startedAt)
          : firstUse
            ? `First used ${formatDate(anomaly.startedAt)}`
            : [
                `${formatSignalValue(anomaly.signal, anomaly.observedValue)} at its highest`,
                anomaly.usualValue !== null
                  ? `usually ${formatSignalValue(anomaly.signal, anomaly.usualValue)}`
                  : anomaly.threshold !== null
                    ? `cap ${formatSignalValue(anomaly.signal, anomaly.threshold)}`
                    : null,
                `since ${formatDate(anomaly.startedAt)}`,
                ongoing ? null : `until ${formatDate(anomaly.endedAt as string)}`,
              ]
                .filter(Boolean)
                .join(" · ")}
      </div>
      {activity && <ActivityDetails agentId={agentId} anomalyId={anomaly.id} />}
      <ReviewHistory anomaly={anomaly} />
      {canReview && <ReviewActions anomaly={anomaly} agentId={agentId} />}
    </li>
  );
}

/** Why nothing new is being flagged, and what the reader can do about it, which depends
 * on who turned the checks off: the platform, the Organization's tier, or the Organization. */
function ChecksOffNotice({ agent, detectionEnabled }: { agent: Agent; detectionEnabled: boolean | undefined }) {
  const { settings } = useAnomalyDetection();
  const { tier } = useTierEntitlements();
  const kept = `What was flagged for ${agent.name} before is kept below.`;
  let notice: { title: string; body: ReactNode } | null = null;
  if (settings && !settings.platformEnabled) {
    notice = {
      title: "Unusual activity checks are turned off",
      body: `They are off for every organization for now, so nothing new is flagged. ${kept}`,
    };
  } else if (settings && !settings.tierAllows) {
    notice = {
      title: tier?.name
        ? `Your organization's tier, ${tier.name}, doesn't include unusual activity checks`
        : "Your organization's tier doesn't include unusual activity checks",
      body: (
        <>
          Nothing new is flagged. {kept}{" "}
          <Link href={`/dashboard/${agent.organizationId}/settings?tab=tier`}>See your tier</Link>
        </>
      ),
    };
  } else if (detectionEnabled === false) {
    notice = {
      title: "Unusual activity checks are off for this organization",
      body: (
        <>
          Nothing new is flagged.{" "}
          <Link href={`/dashboard/${agent.organizationId}/settings?tab=unusual-activity`}>
            Turn them on in Settings
          </Link>
        </>
      ),
    };
  }
  if (!notice) return null;
  return (
    <div className="border-b px-5 py-3.5" style={{ borderColor: "var(--line)" }}>
      <AnomalyAlert tone="notice" title={notice.title}>
        {notice.body}
      </AnomalyAlert>
    </div>
  );
}

function FlaggedActivity({
  agent,
  detectionEnabled,
  canReview,
}: {
  agent: Agent;
  detectionEnabled: boolean | undefined;
  canReview: boolean;
}) {
  // Opens on what still needs review, as the Organization's page does, so resolved
  // items stop crowding the list without being deleted. Kept in the address like that
  // page's filter, so a reload or a shared link keeps it.
  const [status, setStatus] = useQueryState(
    "anomalyStatus",
    parseAsStringEnum([...REVIEW_PARAM_CHOICES]).withOptions({ history: "replace", scroll: false }),
  );
  const review = reviewFromParam(status);
  const { anomalies, isLoading, error, refetch, hasMore, loadMore, isLoadingMore } = useAgentAnomalies(
    agent.id,
    review ? REVIEW_FILTERS[review].statuses : [],
  );
  const empty =
    review === "unresolved"
      ? `Nothing flagged for ${agent.name} needs review.`
      : review === "resolved"
        ? `Nothing flagged for ${agent.name} has been resolved.`
        : `Nothing unusual has been flagged for ${agent.name}.`;
  return (
    <section className="af-card overflow-hidden" aria-label="Flagged activity">
      <header
        className="flex flex-wrap items-end justify-between gap-3 border-b px-5 py-3.5"
        style={{ borderColor: "var(--line)" }}
      >
        <div>
          <h3 className="m-0 text-[0.98rem] font-semibold" style={{ color: "var(--ink)" }}>
            Flagged activity
          </h3>
          <Muted>What {agent.name} did that was unusual for it, most recent first.</Muted>
        </div>
        <TaskFilterSelect
          label="Status"
          allLabel="Any status"
          value={review}
          options={Object.entries(REVIEW_FILTERS).map(([value, { label }]) => ({ value, label }))}
          onChange={(next) => void setStatus(paramFromReview(next))}
        />
      </header>
      <ChecksOffNotice agent={agent} detectionEnabled={detectionEnabled} />
      {isLoading ? (
        <div className="flex items-center gap-2 px-5 py-4 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          <Loader2 size={15} className="animate-spin" /> Loading flagged activity…
        </div>
      ) : error || !anomalies ? (
        <AppErrorState error={error} title="We couldn't load flagged activity" onRetry={() => void refetch()} />
      ) : anomalies.length === 0 ? (
        <div className="px-5 py-4">
          <Muted>{empty}</Muted>
        </div>
      ) : (
        <>
          <ul className="m-0 list-none p-0">
            {anomalies.map((anomaly) => (
              <AnomalyRow key={anomaly.id} anomaly={anomaly} agentId={agent.id} canReview={canReview} />
            ))}
          </ul>
          {hasMore && (
            <div className="border-t px-5 py-3" style={{ borderColor: "var(--line)" }}>
              <button
                type="button"
                className="af-btn af-btn-ghost af-btn-sm"
                disabled={isLoadingMore}
                onClick={() => {
                  void loadMore();
                }}
              >
                {isLoadingMore ? "Loading…" : "Load more"}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function UsedList({ label, items, note }: { label: string; items: string[]; note?: string }) {
  return (
    <Fact label={label}>
      {items.length === 0 ? (
        <span style={{ color: "var(--ink-3)" }}>None</span>
      ) : (
        <span className="font-mono text-[0.84rem]">{items.join(", ")}</span>
      )}
      {note && (
        <span className="mt-0.5 block text-[0.78rem]" style={{ color: "var(--ink-3)" }}>
          {note}
        </span>
      )}
    </Fact>
  );
}

function capsSummary(normal: NormalBehaviour): string {
  const caps = [
    normal.override.maxLlmTokensPerHour !== null
      ? `${normal.override.maxLlmTokensPerHour.toLocaleString("en-US")} model tokens`
      : null,
    normal.override.maxLlmCallsPerHour !== null
      ? `${normal.override.maxLlmCallsPerHour.toLocaleString("en-US")} model calls`
      : null,
  ].filter(Boolean);
  return caps.length === 0 ? "No hourly caps" : `At most ${caps.join(" and ")} per hour`;
}

function CapInput({
  label,
  value,
  onChange,
  error,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  error: string | null;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-[0.84rem] font-medium" style={{ color: "var(--ink-2)" }}>
        {label}
      </label>
      <Input
        id={id}
        inputMode="numeric"
        placeholder="No cap"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
      {error && <SettingsErrorText>{error}</SettingsErrorText>}
    </div>
  );
}

function NormalBehaviourSection({ agent }: { agent: Agent }) {
  const { normal, isLoading, error, refetch } = useAgentNormalBehaviour(agent.id);
  const update = useUpdateAnomalyOverride(agent.id);
  const sensitivityLabelId = useId();
  const [editing, setEditing] = useState(false);
  const [sensitivity, setSensitivity] = useState<Sensitivity | null>(null);
  const [tokens, setTokens] = useState<string | null>(null);
  const [calls, setCalls] = useState<string | null>(null);

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
        <Loader2 size={15} className="animate-spin" /> Loading what&apos;s normal for {agent.name}…
      </div>
    );
  }
  if (error || !normal) {
    return (
      <AppErrorState
        error={error}
        title="We couldn't load what's normal for this agent"
        onRetry={() => void refetch()}
      />
    );
  }

  const chosenSensitivity = sensitivity ?? normal.override.sensitivity;
  const tokensValue = tokens ?? normal.override.maxLlmTokensPerHour?.toString() ?? "";
  const callsValue = calls ?? normal.override.maxLlmCallsPerHour?.toString() ?? "";
  const tokensCap = parseCap(tokensValue);
  const callsCap = parseCap(callsValue);
  const invalid = Boolean(tokensCap.error || callsCap.error);
  const dirty =
    chosenSensitivity !== normal.override.sensitivity ||
    tokensCap.cap !== normal.override.maxLlmTokensPerHour ||
    callsCap.cap !== normal.override.maxLlmCallsPerHour;

  function reset() {
    setSensitivity(null);
    setTokens(null);
    setCalls(null);
    update.reset();
  }

  return (
    <SettingsSection
      title="Normal behaviour"
      description={`What ${agent.name} usually does, learned from its last ${BASELINE_DAYS} days.`}
      canEdit={normal.canManage}
      editing={editing}
      onEdit={() => setEditing(true)}
      onCancel={() => {
        reset();
        setEditing(false);
      }}
      onApply={async () => {
        await update.mutateAsync({
          sensitivity: chosenSensitivity,
          maxLlmTokensPerHour: tokensCap.cap,
          maxLlmCallsPerHour: callsCap.cap,
        });
        reset();
      }}
      onApplied={() => setEditing(false)}
      applyDisabled={!dirty || invalid || update.isPending}
      applyLabel="Save"
      applyPendingLabel="Saving…"
      errorsShownInline
      confirm={{
        title: `Change what's normal for ${agent.name}?`,
        description: "The next check uses the new sensitivity and caps. What was already flagged stays as it is.",
      }}
    >
      <div className="flex flex-col gap-5">
        <div>
          <h3 className="m-0 text-[0.98rem] font-semibold" style={{ color: "var(--ink)" }}>
            Normal behaviour
          </h3>
          <Muted>
            What {agent.name} usually does, learned from the hours it was active in the last {BASELINE_DAYS} days.
          </Muted>
        </div>

        {!normal.enoughHistory && (
          <Muted>
            Still learning what&apos;s normal for {agent.name}: nothing is flagged until it has been active on{" "}
            {MIN_ACTIVE_DAYS} different days ({normal.activeDays} so far). Hourly caps apply straight away.
          </Muted>
        )}

        {normal.rates.length > 0 && (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0" aria-label="Usual rates">
            {normal.rates.map((rate) => (
              <li key={rate.signal} className="text-[0.86rem]" style={{ color: "var(--ink-2)" }}>
                <span className="font-medium" style={{ color: "var(--ink)" }}>
                  {SIGNAL_LABELS[rate.signal]}
                </span>
                {` · usually ${formatSignalValue(rate.signal, rate.usual)}, flagged above ${formatSignalValue(rate.signal, rate.threshold)}`}
              </li>
            ))}
          </ul>
        )}

        <dl className="m-0 grid gap-x-8 gap-y-4 sm:grid-cols-2">
          <UsedList label="Tools" items={normal.tools} />
          <UsedList label="Integration actions" items={normal.integrationActions} />
          <UsedList label="Destinations" items={normal.destinations} note={DESTINATIONS_NOTE} />
        </dl>

        {editing && normal.canManage ? (
          <div className="flex max-w-xl flex-col gap-4">
            <div className="flex flex-col gap-1.5">
              <span id={sensitivityLabelId} className="text-[0.84rem] font-medium" style={{ color: "var(--ink-2)" }}>
                Sensitivity
              </span>
              <Select value={chosenSensitivity} onValueChange={(value) => setSensitivity(value as Sensitivity)}>
                <SelectTrigger aria-labelledby={sensitivityLabelId} className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    {(["LOW", "NORMAL", "HIGH"] as const).map((option) => (
                      <SelectItem key={option} value={option}>
                        {SENSITIVITY_LABELS[option]}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                </SelectContent>
              </Select>
              <Muted>{SENSITIVITY_HINTS[chosenSensitivity]}</Muted>
            </div>
            <CapInput label="Most tokens per hour" value={tokensValue} onChange={setTokens} error={tokensCap.error} />
            <CapInput label="Most model calls per hour" value={callsValue} onChange={setCalls} error={callsCap.error} />
            <Muted>A cap is flagged whenever it is passed, whatever is usual.</Muted>
            {update.error && (
              <AnomalyAlert title="These settings weren't saved">
                {errorMessage(update.error, "The save failed. Try again.")}
              </AnomalyAlert>
            )}
          </div>
        ) : (
          <dl className="m-0 grid gap-x-8 gap-y-4 sm:grid-cols-2">
            <Fact label="Sensitivity">{SENSITIVITY_LABELS[normal.override.sensitivity]} sensitivity</Fact>
            <Fact label="Hourly caps">{capsSummary(normal)}</Fact>
          </dl>
        )}
      </div>
    </SettingsSection>
  );
}

/** Shown only to Organization Owners and Admins. */
export function AgentAnomaliesTab({ agent }: { agent: Agent }) {
  const { normal } = useAgentNormalBehaviour(agent.id);
  return (
    <div className="flex flex-col gap-6">
      <QuarantineBanner agent={agent} canRelease={normal?.canManage ?? false} />
      <FlaggedActivity
        agent={agent}
        detectionEnabled={normal?.detectionEnabled}
        canReview={normal?.canManage ?? false}
      />
      <NormalBehaviourSection agent={agent} />
    </div>
  );
}
