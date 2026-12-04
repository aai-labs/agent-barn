"use client";

import { useStorageHealth } from "../hooks/use-environment-health";
import { HealthFrame, SourcesNotice } from "./health-frame";
import { StorageSkeleton } from "./health-skeletons";
import { VolumesPanel } from "./volumes-panel";

/** What the volume claims ask for, by owner, how full each volume is, and Garage's disk. */
export function StorageHealthPage() {
  return (
    <HealthFrame part="storage" query={useStorageHealth()} skeleton={<StorageSkeleton />}>
      {(health, states) => (
        <>
          <SourcesNotice sources={health.sources} />
          <VolumesPanel
            volumes={health.volumes}
            attentionTotal={health.totals.volumeClaims}
            usageTotal={health.totals.volumeUsage}
            state={states.volume_claims}
            garage={health.garage}
            garageState={states.garage}
          />
        </>
      )}
    </HealthFrame>
  );
}
