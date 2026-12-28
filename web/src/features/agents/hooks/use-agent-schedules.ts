import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import {
  type Agent,
  type AgentSchedule,
  type AgentSchedules,
  AgentSchedulesSchema,
  type AgentSkill,
  AgentSkillsSchema,
  type AgentTool,
  AgentToolsSchema,
} from "../schemas";
import { agentsKey, canAgent } from "../utils";

/** How often an open panel reads again. The API keeps what it read for as long. */
export const SCHEDULES_REFRESH_MS = 15_000;

export type ScheduleAction = "pause" | "resume" | "remove";
/** Only what changed is sent. `timezone` is the IANA zone a cron schedule runs in. */
export type ScheduleEdit = {
  schedule?: string;
  timezone?: string;
  prompt?: string;
  skills?: string[];
  // Tool names a job is limited to, or "all" for every tool.
  tools?: string[] | "all";
};

/** The skills one of the Agent's jobs can attach, read while a form needs them. */
export function useAgentScheduleSkills(agentId: string, enabled: boolean) {
  const orgApiBase = useOrganizationApiBase();
  const agentApiBase = `${orgApiBase}/agents/${agentId}`;
  const query = useQuery({
    queryKey: [...agentsKey.schedules(agentId), "skills"],
    queryFn: async () =>
      (
        await api.get<{ skills: AgentSkill[] }>(`${agentApiBase}/schedules/skills`, {
          schema: AgentSkillsSchema,
        })
      ).data.skills,
    enabled,
    staleTime: 60_000,
  });
  return { skills: query.data ?? [], isLoadingSkills: query.isLoading, skillsError: query.error };
}

/** The tools one of the Agent's jobs can be limited to, read while a form needs them. */
export function useAgentScheduleTools(agentId: string, enabled: boolean) {
  const orgApiBase = useOrganizationApiBase();
  const agentApiBase = `${orgApiBase}/agents/${agentId}`;
  const query = useQuery({
    queryKey: [...agentsKey.schedules(agentId), "tools"],
    queryFn: async () =>
      (
        await api.get<{ tools: AgentTool[] }>(`${agentApiBase}/schedules/tools`, {
          schema: AgentToolsSchema,
        })
      ).data.tools,
    enabled,
    staleTime: 60_000,
  });
  return { tools: query.data ?? [], isLoadingTools: query.isLoading, toolsError: query.error };
}

/** The Agent's scheduled jobs (with its Bots' on a Parent Agent), and pausing or removing one. */
export function useAgentSchedules(agent: Agent) {
  const orgApiBase = useOrganizationApiBase();
  const agentApiBase = `${orgApiBase}/agents/${agent.id}`;
  const queryClient = useQueryClient();

  const query = useQuery({
    queryKey: agentsKey.schedules(agent.id),
    queryFn: async () =>
      (
        await api.get<AgentSchedules>(`${agentApiBase}/schedules`, {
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
      await api.patch(`${orgApiBase}/agents/${schedule.agentId}/schedules/${encodeURIComponent(schedule.id)}`, changes);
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
