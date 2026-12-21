"use client";

import { useWorkloadsHealth } from "../hooks/use-environment-health";
import { EventsPanel } from "./events-panel";
import { HealthFrame, SourcesNotice } from "./health-frame";
import { WorkloadsSkeleton } from "./health-skeletons";
import { ScheduledPanel } from "./scheduled-panel";
import { WorkloadsPanel } from "./workloads-panel";

/** Pods that need a look, the scheduled jobs, and recent cluster warnings. */
export function WorkloadsHealthPage() {
  return (
    <HealthFrame part="workloads" query={useWorkloadsHealth()} skeleton={<WorkloadsSkeleton />}>
      {(health, states) => (
        <>
          <SourcesNotice sources={health.sources} />
          <WorkloadsPanel
            workloads={health.workloads}
            issuesTotal={health.totals.podIssues}
            podsState={states.pods}
            restartWindowDays={health.restartWindowDays}
          />
          <ScheduledPanel
            cronJobs={health.cronJobs}
            state={states.cron_jobs}
            runsState={states.jobs}
            jobEngineDashboardUrl={health.jobEngineDashboardUrl}
          />
          <EventsPanel events={health.events} total={health.totals.events} state={states.events} />
        </>
      )}
    </HealthFrame>
  );
}
