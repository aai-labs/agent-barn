"use client";

import { type FormEvent, useState } from "react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { formatSpend } from "@/features/costs/format";
import { formatDate, formatRelativeTime } from "@/shared/date";

import { type ScheduleAction, type ScheduleEdit, useAgentSchedules } from "../hooks/use-agent-schedules";
import {
  agentClockTime,
  changesClocks,
  DAY_ORDER,
  describeRepeat,
  describeSchedule,
  formatTime,
  FULL_DAY,
  readSchedule,
  type Repeat,
  scheduleFor,
  SHORT_DAY,
  viewerZone,
} from "../schedule-repeat";
import type { Agent, AgentSchedule, AgentSchedules } from "../schemas";

const STATE_LABEL: Record<AgentSchedule["state"], string> = {
  active: "Active",
  paused: "Paused",
  finished: "Finished",
};

/**
 * The jobs the Agent (and, on a Parent Agent, each of its Bots) runs on its own schedule,
 * with what each last produced, which ones mostly say nothing, and pausing or removing them.
 */
export function AgentSchedulesPanel({ agent }: { agent: Agent }) {
  const { schedules, sources, isLoadingSchedules, schedulesError, refetchSchedules, change, edit } =
    useAgentSchedules(agent);
  const [removing, setRemoving] = useState<AgentSchedule | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  async function run(schedule: AgentSchedule, action: ScheduleAction) {
    setFailed(null);
    try {
      await change.mutateAsync({ schedule, action });
      return true;
    } catch (error) {
      setFailed(error instanceof Error ? error.message : "Couldn't change the schedule.");
      return false;
    }
  }

  async function confirmRemove() {
    if (removing && (await run(removing, "remove"))) setRemoving(null);
  }

  return (
    <section className="af-card p-4" data-testid="agent-schedules" aria-label="Schedules">
      <div className="mb-3 min-w-0">
        {/* Below lg the Agent page already titles the tab "Schedules". */}
        <h2 className="m-0 hidden text-[14px] font-semibold lg:block" style={{ color: "var(--ink)" }}>
          Schedules
        </h2>
        <p className="m-0 max-w-[70ch] text-[12px] lg:mt-1" style={{ color: "var(--ink-4)" }}>
          Jobs the agent runs on its own timer. A schedule that mostly produces nothing is flagged, with
          the background wakes found at its run times over the past 7 days.
        </p>
      </div>
      <Freshness agent={agent} sources={sources} />
      {failed && (
        <p className="m-0 mb-3 text-[0.84rem]" role="alert" style={{ color: "var(--err)" }}>
          {failed}
        </p>
      )}
      {isLoadingSchedules ? (
        <Skeleton className="h-[72px] w-full" />
      ) : schedulesError ? (
        <div className="flex items-center gap-3 text-[0.84rem]" style={{ color: "var(--err)" }}>
          Couldn&rsquo;t load the schedules.
          <button type="button" className="af-btn af-btn-sm" onClick={() => void refetchSchedules()}>
            Try again
          </button>
        </div>
      ) : schedules.length === 0 ? (
        <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          {sources.some((source) => source.agentId === agent.id && source.capturedAt === null && source.stale)
            ? "Start the agent to see its schedules."
            : "This agent has no schedules."}
        </p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {schedules.map((schedule) => (
            <ScheduleRow
              key={`${schedule.agentId}:${schedule.id}`}
              schedule={schedule}
              ownerLabel={schedule.agentId === agent.id ? null : schedule.agentName}
              current={!sources.some((source) => source.agentId === schedule.agentId && source.stale)}
              runtime={agent.agentType}
              busy={change.isPending || edit.isPending}
              onChange={(action) => (action === "remove" ? setRemoving(schedule) : void run(schedule, action))}
              onEdit={async (changes) => {
                await edit.mutateAsync({ schedule, changes });
              }}
            />
          ))}
        </ul>
      )}
      <ConfirmationDialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open) {
            setRemoving(null);
            setFailed(null);
          }
        }}
        title={`Remove ${removing?.name ?? "this schedule"}?`}
        description={
          <>
            The job is deleted, and the agent won&rsquo;t create it again when it starts. To stop it for now
            and keep it, pause it instead.
            {failed && (
              <span className="mt-2 block" style={{ color: "var(--err)" }}>
                {failed}
              </span>
            )}
          </>
        }
        confirmLabel="Remove"
        pendingLabel="Removing…"
        isPending={change.isPending}
        onConfirm={confirmRemove}
        variant="destructive"
      />
    </section>
  );
}

function Freshness({ agent, sources }: { agent: Agent; sources: AgentSchedules["sources"] }) {
  // A stopped Agent's Bots stop with it, so the one line about the Agent covers them.
  const stopped = agent.status !== "RUNNING";
  const stale = sources.filter(
    (source) => source.stale && source.capturedAt && (!stopped || source.agentId === agent.id),
  );
  if (stale.length === 0) return null;
  return (
    <div className="mb-3 flex flex-col gap-1 text-[0.8rem]" style={{ color: "var(--ink-4)" }}>
      {stale.map((source) => {
        const when = formatDate(source.capturedAt as string);
        const self = source.agentId === agent.id;
        return (
          <p key={source.agentId} className="m-0">
            {stopped
              ? `This agent is stopped. Its schedules are shown as they were on ${when}.`
              : `Couldn't reach ${self ? "this agent" : source.agentName} just now. Showing its schedules as of ${when}.`}
          </p>
        );
      })}
    </div>
  );
}

function ScheduleRow({
  schedule,
  ownerLabel,
  current,
  runtime,
  busy,
  onChange,
  onEdit,
}: {
  schedule: AgentSchedule;
  runtime: "hermes" | "openclaw";
  ownerLabel: string | null;
  // False when these are kept from an earlier read: a stopped Agent runs nothing next.
  current: boolean;
  busy: boolean;
  onChange: (action: ScheduleAction) => void;
  onEdit: (changes: ScheduleEdit) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  return (
    <li
      className="flex flex-col gap-2 rounded-xl px-3.5 py-3"
      style={{ border: "1px solid var(--line)", background: "var(--bg-soft)" }}
      data-testid="agent-schedule"
      aria-label={schedule.name}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="break-all text-[0.9rem] font-medium" style={{ color: "var(--ink)" }}>
              {schedule.name}
            </span>
            <Badge tone={schedule.state === "active" ? "ok" : "muted"}>{STATE_LABEL[schedule.state]}</Badge>
            {schedule.managed && <Badge tone="muted">Built in</Badge>}
            {schedule.noisy && <Badge tone="warn">Mostly says nothing</Badge>}
            {ownerLabel && <Badge tone="muted">{ownerLabel}</Badge>}
          </div>
          <p className="m-0 mt-1 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
            {[
              describeSchedule(schedule.schedule, viewerZone()),
              schedule.lastRunAt
                ? `last ran ${formatRelativeTime(schedule.lastRunAt)}${schedule.lastStatus === "error" ? " (failed)" : ""}`
                : "hasn't run yet",
              current && schedule.state === "active" && schedule.nextRunAt ? `next ${formatRelativeTime(schedule.nextRunAt)}` : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
        {schedule.canManage && !editing && (
          <div className="flex flex-shrink-0 gap-2">
            <button
              type="button"
              className="af-btn af-btn-sm"
              disabled={busy}
              aria-label={`Edit ${schedule.name}`}
              onClick={() => setEditing(true)}
            >
              Edit
            </button>
            {schedule.state === "active" && (
              <button
                type="button"
                className="af-btn af-btn-sm"
                disabled={busy}
                aria-label={`Pause ${schedule.name}`}
                onClick={() => onChange("pause")}
              >
                Pause
              </button>
            )}
            {schedule.state === "paused" && (
              <button
                type="button"
                className="af-btn af-btn-sm"
                disabled={busy}
                aria-label={`Resume ${schedule.name}`}
                onClick={() => onChange("resume")}
              >
                Resume
              </button>
            )}
            <button
              type="button"
              className="af-btn af-btn-sm"
              disabled={busy}
              aria-label={`Remove ${schedule.name}`}
              onClick={() => onChange("remove")}
            >
              Remove
            </button>
          </div>
        )}
      </div>
      {editing && (
        <ScheduleEditForm
          schedule={schedule}
          runtime={runtime}
          busy={busy}
          onSave={async (changes) => {
            await onEdit(changes);
            setEditing(false);
          }}
          onCancel={() => setEditing(false)}
        />
      )}
      {schedule.failedRuns > 0 && (
        <p className="m-0 text-[0.8rem]" style={{ color: "var(--warn)" }}>
          {`${schedule.failedRuns} of ${schedule.recentRuns} runs in the past 7 days failed.`}
        </p>
      )}
      {schedule.noisy && (
        <p className="m-0 text-[0.8rem]" style={{ color: "var(--warn)" }}>
          {schedule.failedRuns > 0
            ? `${schedule.silentRuns} of ${schedule.recentRuns - schedule.failedRuns} finished runs in the past 7 days produced nothing to report`
            : `${schedule.silentRuns} of ${schedule.recentRuns} runs in the past 7 days produced nothing to report`}
          {schedule.backgroundWakes > 0 &&
            `, with ${schedule.backgroundWakes} background ${schedule.backgroundWakes === 1 ? "wake" : "wakes"}` +
              (schedule.backgroundSpend !== null ? ` costing ${formatSpend(schedule.backgroundSpend)}` : "")}
          .
        </p>
      )}
      <div className="text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
        {schedule.lastOutput ? (
          <>
            <span style={{ color: "var(--ink-4)" }}>
              Last useful output{schedule.lastOutputAt ? `, ${formatRelativeTime(schedule.lastOutputAt)}` : ""}:
            </span>{" "}
            <span className="whitespace-pre-line break-words" style={{ color: "var(--ink-2)" }}>
              {schedule.lastOutput}
            </span>
          </>
        ) : (
          <span style={{ color: "var(--ink-4)" }}>No useful output in its recent runs.</span>
        )}
      </div>
    </li>
  );
}

type Kind = Repeat["kind"];

const KIND_LABEL: Record<Kind, string> = {
  minutes: "Every few minutes",
  hours: "Every few hours",
  daily: "Every day",
  weekdays: "Weekdays",
  weekly: "On chosen days",
};

/** A new repeat of `kind`, keeping what carries over from `from`. */
function switchKind(kind: Kind, from: Repeat): Repeat {
  if (kind === from.kind) return from;
  const time = "time" in from ? from.time : "09:00";
  if (kind === "minutes") return { kind, every: 30 };
  if (kind === "hours") return { kind, every: 1 };
  if (kind === "weekly") return { kind, days: from.kind === "weekdays" ? [1, 2, 3, 4, 5] : [], time };
  return { kind, time };
}

function ScheduleEditForm({
  schedule,
  runtime,
  busy,
  onSave,
  onCancel,
}: {
  schedule: AgentSchedule;
  runtime: "hermes" | "openclaw";
  busy: boolean;
  onSave: (changes: ScheduleEdit) => Promise<void>;
  onCancel: () => void;
}) {
  const zone = viewerZone();
  const [original] = useState(() => readSchedule(schedule.schedule, zone));
  // Null while a schedule the picker can't show is kept as it is.
  const [repeat, setRepeat] = useState<Repeat | null>(original);
  const [prompt, setPrompt] = useState(schedule.prompt ?? "");
  const [problem, setProblem] = useState<string | null>(null);
  const id = `schedule-${schedule.agentId}-${schedule.id}`;
  const agentTime = repeat && runtime === "hermes" ? agentClockTime(repeat, zone) : null;

  async function save(event: FormEvent) {
    event.preventDefault();
    const changes: ScheduleEdit = {};
    if (repeat && JSON.stringify(repeat) !== JSON.stringify(original)) {
      if ((repeat.kind === "minutes" || repeat.kind === "hours") && !(Number.isInteger(repeat.every) && repeat.every > 0)) {
        setProblem("Enter how often, as a whole number.");
        return;
      }
      if ("time" in repeat && !repeat.time) {
        setProblem("Pick a time.");
        return;
      }
      if (repeat.kind === "weekly" && repeat.days.length === 0) {
        setProblem("Pick at least one day.");
        return;
      }
      Object.assign(changes, scheduleFor(repeat, runtime, zone));
    }
    if (schedule.prompt !== null && prompt.trim() !== schedule.prompt.trim()) {
      if (!prompt.trim()) {
        setProblem("Instructions can't be empty.");
        return;
      }
      changes.prompt = prompt.trim();
    }
    if (Object.keys(changes).length === 0) {
      onCancel();
      return;
    }
    setProblem(null);
    try {
      await onSave(changes);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "Couldn't change the schedule.");
    }
  }

  const labelClass = "mb-1 block text-[0.8rem] font-medium";
  return (
    <form
      aria-label={`Edit ${schedule.name}`}
      className="flex flex-col gap-3 rounded-lg p-3"
      style={{ border: "1px solid var(--line)", background: "var(--bg)" }}
      onSubmit={(event) => void save(event)}
    >
      {repeat === null ? (
        <div className="flex flex-wrap items-center gap-2 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
          <span>Custom schedule: {schedule.schedule}</span>
          <button
            type="button"
            className="af-btn af-btn-sm"
            disabled={busy}
            onClick={() => setRepeat({ kind: "daily", time: "09:00" })}
          >
            Change schedule
          </button>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label htmlFor={`${id}-kind`} className={labelClass} style={{ color: "var(--ink)" }}>
                Repeats
              </label>
              <select
                id={`${id}-kind`}
                className="af-input"
                value={repeat.kind}
                disabled={busy}
                onChange={(event) => setRepeat(switchKind(event.target.value as Kind, repeat))}
              >
                {(Object.keys(KIND_LABEL) as Kind[]).map((kind) => (
                  <option key={kind} value={kind}>
                    {KIND_LABEL[kind]}
                  </option>
                ))}
              </select>
            </div>
            {(repeat.kind === "minutes" || repeat.kind === "hours") && (
              <div>
                <label htmlFor={`${id}-every`} className={labelClass} style={{ color: "var(--ink)" }}>
                  Every
                </label>
                <div className="flex items-center gap-2 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
                  <input
                    id={`${id}-every`}
                    type="number"
                    min={1}
                    max={repeat.kind === "minutes" ? 1440 : 168}
                    className="af-input max-w-[6rem]"
                    value={Number.isNaN(repeat.every) ? "" : repeat.every}
                    disabled={busy}
                    onChange={(event) => setRepeat({ ...repeat, every: event.target.valueAsNumber })}
                  />
                  {repeat.kind}
                </div>
              </div>
            )}
            {"time" in repeat && (
              <div>
                <label htmlFor={`${id}-time`} className={labelClass} style={{ color: "var(--ink)" }}>
                  At
                </label>
                <input
                  id={`${id}-time`}
                  type="time"
                  className="af-input"
                  value={repeat.time}
                  disabled={busy}
                  onChange={(event) => setRepeat({ ...repeat, time: event.target.value })}
                />
              </div>
            )}
          </div>
          {repeat.kind === "weekly" && (
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Days">
              {DAY_ORDER.map((day) => {
                const on = repeat.days.includes(day);
                return (
                  <button
                    key={day}
                    type="button"
                    className={`af-btn af-btn-sm ${on ? "af-btn-primary" : ""}`}
                    aria-pressed={on}
                    aria-label={FULL_DAY[day]}
                    disabled={busy}
                    onClick={() =>
                      setRepeat({
                        ...repeat,
                        days: on ? repeat.days.filter((item) => item !== day) : [...repeat.days, day].sort((a, b) => a - b),
                      })
                    }
                  >
                    {SHORT_DAY[day]}
                  </button>
                );
              })}
            </div>
          )}
          <p className="m-0 text-[0.75rem]" style={{ color: "var(--ink-4)" }}>
            {"time" in repeat ? `${describeRepeat(repeat)}, your time (${zone}).` : `${describeRepeat(repeat)}.`}
            {agentTime && ` The agent runs it at ${formatTime(agentTime)} UTC.`}
            {agentTime && changesClocks(zone) && " It moves by an hour when clocks change."}
          </p>
        </div>
      )}
      {schedule.prompt !== null && (
        <div>
          <label htmlFor={`${id}-prompt`} className={labelClass} style={{ color: "var(--ink)" }}>
            Instructions
          </label>
          <textarea
            id={`${id}-prompt`}
            className="af-input min-h-24 w-full resize-y"
            value={prompt}
            maxLength={5000}
            onChange={(event) => setPrompt(event.target.value)}
            disabled={busy}
          />
        </div>
      )}
      {problem && (
        <p className="m-0 text-[0.8rem]" role="alert" style={{ color: "var(--err)" }}>
          {problem}
        </p>
      )}
      <div className="flex gap-2">
        <button type="submit" className="af-btn af-btn-sm af-btn-primary" disabled={busy}>
          Save
        </button>
        <button type="button" className="af-btn af-btn-sm" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function Badge({ tone, children }: { tone: "ok" | "muted" | "warn"; children: string }) {
  const color = tone === "ok" ? "var(--ok)" : tone === "warn" ? "var(--warn)" : "var(--ink-4)";
  return (
    <span
      className="rounded-full px-2 py-[1px] text-[0.72rem] font-medium"
      style={{ border: `1px solid ${color}`, color }}
    >
      {children}
    </span>
  );
}
