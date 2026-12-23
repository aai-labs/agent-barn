"use client";

import { useEffect, useState } from "react";

import { Skeleton } from "@/components/ui/skeleton";

/** How long a part may load before the page says it is still reading rather than stuck. */
const SLOW_AFTER_MS = 4_000;

/** A titled section's place, with its list of rows or grid of tiles, so nothing jumps when it arrives. */
function SectionSkeleton({ rows = 0, tiles = 0, bar = false }: { rows?: number; tiles?: number; bar?: boolean }) {
  return (
    <div className="mb-6">
      <Skeleton className="mb-1.5 h-4 w-40" />
      <Skeleton className="mb-3 h-3 w-full max-w-md" />
      {tiles > 0 && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          {Array.from({ length: tiles }, (_, index) => (
            <Skeleton key={index} className="h-[98px] rounded-xl" />
          ))}
        </div>
      )}
      {bar && <Skeleton className="mb-3 h-[88px] w-full rounded-xl" />}
      {rows > 0 && (
        <div className="af-card divide-y" style={{ borderColor: "var(--line)" }}>
          {Array.from({ length: rows }, (_, index) => (
            <div key={index} className="flex items-center gap-3 px-4 py-3">
              <Skeleton className="h-2 w-2 rounded-full" />
              <Skeleton className="h-3 flex-1" style={{ maxWidth: `${60 - index * 8}%` }} />
              <Skeleton className="ml-auto h-3 w-16" />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** Said once a part has been loading for a while, so a slow cluster never reads as a stuck page. */
function SlowNotice() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    return () => clearTimeout(timer);
  }, []);
  return (
    <p className="m-0 mb-4 min-h-[18px] text-[12.5px]" style={{ color: "var(--ink-4)" }} role="status">
      {slow ? "Still reading the cluster and monitoring. A busy cluster can take a few seconds…" : ""}
    </p>
  );
}

function PartSkeleton({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div aria-busy="true" aria-label={label} data-testid="environment-loading">
      <SlowNotice />
      {children}
    </div>
  );
}

export function OverviewSkeleton() {
  return (
    <PartSkeleton label="Loading capacity and platform services…">
      <SectionSkeleton tiles={4} />
      <SectionSkeleton rows={5} />
    </PartSkeleton>
  );
}

export function AgentsSkeleton() {
  return (
    <PartSkeleton label="Loading agents…">
      <SectionSkeleton rows={2} />
      <SectionSkeleton rows={3} />
      <SectionSkeleton rows={2} />
    </PartSkeleton>
  );
}

export function WorkloadsSkeleton() {
  return (
    <PartSkeleton label="Loading workloads…">
      <SectionSkeleton rows={2} />
      <SectionSkeleton rows={3} />
      <SectionSkeleton rows={2} />
    </PartSkeleton>
  );
}

export function StorageSkeleton() {
  return (
    <PartSkeleton label="Loading storage…">
      <SectionSkeleton bar rows={4} />
    </PartSkeleton>
  );
}
