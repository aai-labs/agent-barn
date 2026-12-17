"use client";

import { type FormEvent, useState } from "react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { formatSpend } from "@/features/costs/format";
import { formatDate, formatRelativeTime } from "@/shared/date";

import { isScheduleText, type ScheduleAction, type ScheduleEdit, useAgentSchedules } from "../hooks/use-agent-schedules";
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
  busy,
  onChange,
  onEdit,
}: {
  schedule: AgentSchedule;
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
              schedule.schedule,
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

function ScheduleEditForm({
  schedule,
  busy,
  onSave,
  onCancel,
}: {
  schedule: AgentSchedule;
  busy: boolean;
  onSave: (changes: ScheduleEdit) => Promise<void>;
  onCancel: () => void;
}) {
  // OpenClaw shows a cron job's own timezone after it, as "0 9 * * 1-5 (Europe/Berlin)"; the
  // timezone is kept on save, so only the expression is edited.
  const zoned = / \(([^()]+)\)$/.exec(schedule.schedule);
  const original = zoned ? schedule.schedule.slice(0, zoned.index) : schedule.schedule;
  const [timing, setTiming] = useState(original);
  const [prompt, setPrompt] = useState(schedule.prompt ?? "");
  const [problem, setProblem] = useState<string | null>(null);
  const id = `schedule-${schedule.agentId}-${schedule.id}`;

  async function save(event: FormEvent) {
    event.preventDefault();
    const changes: ScheduleEdit = {};
    if (timing.trim() !== original) {
      if (!isScheduleText(timing.trim())) {
        setProblem("Use every 30m, every 2h or every 1d, or a cron expression such as 0 9 * * 1-5.");
        return;
      }
      changes.schedule = timing.trim();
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

  return (
    <form
      aria-label={`Edit ${schedule.name}`}
      className="flex flex-col gap-3 rounded-lg p-3"
      style={{ border: "1px solid var(--line)", background: "var(--bg)" }}
      onSubmit={(event) => void save(event)}
    >
      <div>
        <label htmlFor={`${id}-timing`} className="mb-1 block text-[0.8rem] font-medium" style={{ color: "var(--ink)" }}>
          Schedule
        </label>
        <input
          id={`${id}-timing`}
          className="af-input w-full font-mono text-[0.8rem]"
          value={timing}
          maxLength={100}
          onChange={(event) => setTiming(event.target.value)}
          disabled={busy}
        />
        <p className="m-0 mt-1 text-[0.75rem]" style={{ color: "var(--ink-4)" }}>
          every 30m, every 2h or every 1d, or a cron expression such as 0 9 * * 1-5.
          {zoned && ` Times are in ${zoned[1]}.`}
        </p>
      </div>
      {schedule.prompt !== null && (
        <div>
          <label htmlFor={`${id}-prompt`} className="mb-1 block text-[0.8rem] font-medium" style={{ color: "var(--ink)" }}>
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
