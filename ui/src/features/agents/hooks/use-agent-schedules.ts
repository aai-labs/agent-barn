"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { type Agent, type AgentSchedule, type AgentSchedules, AgentSchedulesSchema } from "../schemas";
import { agentsKey, canAgent } from "../utils";

/** How often an open panel reads again. The API keeps what it read for as long. */
export const SCHEDULES_REFRESH_MS = 15_000;

export type ScheduleAction = "pause" | "resume" | "remove";
/** Only what changed is sent. */
export type ScheduleEdit = { schedule?: string; prompt?: string };

const EVERY = /^every [1-9][0-9]{0,4}[mhd]$/;
// Minute, hour, day of month, month, day of week (0 and 7 are Sunday).
const CRON_RANGES: [number, number][] = [
  [0, 59],
  [0, 23],
  [1, 31],
  [1, 12],
  [0, 7],
];
const CRON_ITEM = /^(\*|(\d+)(?:-(\d+))?)(?:\/(\d+))?$/;

/** The schedules the API accepts: `every <n>m|h|d`, or five cron fields within range. */
export function isScheduleText(text: string): boolean {
  if (EVERY.test(text)) return true;
  const fields = text.split(" ");
  return (
    fields.length === 5 &&
    fields.every((field, position) => {
      const [low, high] = CRON_RANGES[position];
      return field.split(",").every((item) => {
        const match = CRON_ITEM.exec(item);
        if (!match) return false;
        const [, , start, end, step] = match;
        if (step !== undefined && Number(step) === 0) return false;
        if (start !== undefined && (Number(start) < low || Number(start) > high)) return false;
        return end === undefined || (Number(end) >= Number(start) && Number(end) <= high);
      });
    })
  );
}

/** The Agent's scheduled jobs (with its Bots' on a Parent Agent), and pausing or removing one. */
export function useAgentSchedules(agent: Agent) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();

  const query = useQuery({
    queryKey: agentsKey.schedules(agent.id),
    queryFn: async () =>
      (
        await api.get<AgentSchedules>(`${orgApiBase}/agents/${agent.id}/schedules`, {
          schema: AgentSchedulesSchema,
        })
      ).data,
    enabled: canAgent(agent, "activity.read"),
    staleTime: SCHEDULES_REFRESH_MS,
    refetchInterval: SCHEDULES_REFRESH_MS,
  });

  const change = useMutation({
    // A schedule belongs to the Agent or one of its Bots, and is changed through its owner.
    mutationFn: async ({ schedule, action }: { schedule: AgentSchedule; action: ScheduleAction }) => {
      const path = `${orgApiBase}/agents/${schedule.agentId}/schedules/${encodeURIComponent(schedule.id)}`;
      if (action === "remove") await api.delete(path);
      else await api.post(`${path}/${action}`);
    },
    onSettled: async (_data, _error, { schedule }) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: agentsKey.schedules(agent.id) }),
        queryClient.invalidateQueries({ queryKey: agentsKey.schedules(schedule.agentId) }),
      ]);
    },
  });

  const edit = useMutation({
    mutationFn: async ({ schedule, changes }: { schedule: AgentSchedule; changes: ScheduleEdit }) => {
      await api.patch(
        `${orgApiBase}/agents/${schedule.agentId}/schedules/${encodeURIComponent(schedule.id)}`,
        changes,
      );
    },
    onSettled: async (_data, _error, { schedule }) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: agentsKey.schedules(agent.id) }),
        queryClient.invalidateQueries({ queryKey: agentsKey.schedules(schedule.agentId) }),
      ]);
    },
  });

  return {
    schedules: query.data?.schedules ?? [],
    sources: query.data?.sources ?? [],
    isLoadingSchedules: query.isLoading,
    schedulesError: query.error,
    refetchSchedules: query.refetch,
    change,
    edit,
  };
}
