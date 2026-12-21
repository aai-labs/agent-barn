"use client";

import { useAgentsHealth } from "../hooks/use-environment-health";
import { AgentProblemsPanel } from "./agent-problems-panel";
import { BackupsPanel } from "./backups-panel";
import { HealthFrame, SourcesNotice } from "./health-frame";
import { AgentsSkeleton } from "./health-skeletons";
import { IdleAgentsPanel } from "./idle-agents-panel";

/** Agents that need attention, their scheduled backups, and the idle ones. */
export function AgentsHealthPage() {
  return (
    <HealthFrame part="agents" query={useAgentsHealth()} skeleton={<AgentsSkeleton />}>
      {(health, states) => (
        <>
          <SourcesNotice sources={health.sources} />
          <AgentProblemsPanel
            failed={health.failedAgents}
            unhealthy={health.unhealthyRuntimes}
            failedTotal={health.totals.failedAgents}
            unhealthyTotal={health.totals.unhealthyRuntimes}
            monitoringState={states.prometheus}
          />
          <BackupsPanel backups={health.backups} />
          <IdleAgentsPanel
            idle={health.idleAgents}
            total={health.totals.idleAgents}
            idleAfterDays={health.idleAfterDays}
          />
        </>
      )}
    </HealthFrame>
  );
}
