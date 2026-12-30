import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useRestartAgent } from "@/features/agents/hooks/use-restart-agent";

import type { NetworkAccess } from "../schemas";
import { networkAccessKey } from "../utils";

const RESTARTS_AT_ONCE = 3;

type AgentToRestart = NetworkAccess["agentsToRestart"][number];

/** Restarts several Agents, a few at a time. One that fails does not hold up the others. */
export function useRestartAgents(organizationId: string) {
  const queryClient = useQueryClient();
  const { restart } = useRestartAgent();
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [failed, setFailed] = useState<AgentToRestart[]>([]);

  async function restartAll(agents: AgentToRestart[]) {
    const waiting = [...agents];
    setFailed([]);
    setProgress({ done: 0, total: agents.length });

    async function restartNext() {
      for (let agent = waiting.shift(); agent; agent = waiting.shift()) {
        const current = agent;
        try {
          await restart(current.id);
        } catch {
          setFailed((others) => [...others, current]);
        }
        setProgress((before) => before && { ...before, done: before.done + 1 });
      }
    }

    await Promise.all(Array.from({ length: RESTARTS_AT_ONCE }, restartNext));
    await queryClient.invalidateQueries({ queryKey: networkAccessKey.settings(organizationId) });
    setProgress(null);
  }

  return { restartAll, progress, failed };
}
