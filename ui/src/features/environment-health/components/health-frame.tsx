import type { ReactNode } from "react";
import Link from "next/link";
import { RefreshCw } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import {
  HealthSectionSchema,
  type EnvironmentSource,
  type HealthSection,
  type SectionHead,
  type SourceState,
} from "../schemas";
import { ENVIRONMENT_HEALTH_PATH, formatTime, SECTION_LABELS, SOURCE_LABELS, SOURCE_STATE_TEXT } from "../utils";

const PARTS: { part: HealthSection | "overview"; label: string; href: string }[] = [
  { part: "overview", label: "Overview", href: ENVIRONMENT_HEALTH_PATH },
  ...HealthSectionSchema.options.map((part) => ({
    part,
    label: SECTION_LABELS[part],
    href: `${ENVIRONMENT_HEALTH_PATH}/${part}`,
  })),
];

export type SourceStates = Partial<Record<EnvironmentSource, SourceState>>;

/** What every part of the page shares: the title, the links between parts, refreshing, loading and errors. */
export function HealthFrame<T extends SectionHead>({
  part,
  query: { health, isLoadingHealth, isFetching, error, refetch },
  children,
}: {
  part: HealthSection | "overview";
  query: {
    health: T | null;
    isLoadingHealth: boolean;
    isFetching: boolean;
    error: Error | null;
    refetch: () => Promise<unknown>;
  };
  children: (health: T, states: SourceStates) => ReactNode;
}) {
  return (
    <div data-testid="environment-health-page">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="m-0 mb-1 text-[28px] font-semibold tracking-tight" style={{ color: "var(--ink)" }}>
            Environment Health
          </h1>
          <p className="m-0 text-[14px]" style={{ color: "var(--ink-3)" }}>
            Platform services, capacity, failing workloads and cluster warnings
            {health && (
              <>
                {" "}
                in <code className="text-[13px]">{health.namespace}</code>
              </>
            )}
            .
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {health && (
            <span className="text-[12.5px]" style={{ color: "var(--ink-4)" }} data-testid="environment-observed-at">
              Updated {formatTime(health.observedAt)}
            </span>
          )}
          <button className="af-btn flex-shrink-0" onClick={() => void refetch()} disabled={isFetching}>
            <RefreshCw size={14} className={isFetching ? "animate-spin" : undefined} /> Refresh
          </button>
        </div>
      </div>

      <nav
        aria-label="Environment health"
        className="mb-6 flex gap-5 overflow-x-auto border-b"
        style={{ borderColor: "var(--line)" }}
      >
        {PARTS.map((item) => (
          <Link
            key={item.part}
            href={item.href}
            aria-current={item.part === part ? "page" : undefined}
            className={cn(
              "-mb-px whitespace-nowrap border-b-2 pb-2.5 text-[14px] font-medium",
              item.part === part ? "border-[var(--ink)] text-[var(--ink)]" : "border-transparent text-[var(--ink-3)]",
            )}
          >
            {item.label}
          </Link>
        ))}
      </nav>

      {error ? (
        <AppErrorState
          error={error}
          title="We couldn't load environment health"
          description="The environment's health is unavailable right now."
          onRetry={() => {
            void refetch();
          }}
          retryLabel="Retry"
          className="min-h-[15rem] p-0"
        />
      ) : isLoadingHealth ? (
        <HealthSkeleton />
      ) : (
        health && (
          <>
            {children(
              health,
              Object.fromEntries(health.sources.map((row) => [row.source, row.state])) as SourceStates,
            )}
          </>
        )
      )}
    </div>
  );
}

/** One line for the sources that could not be read, so a missing part is never mistaken for "all clear". */
export function SourcesNotice({ sources }: { sources: SectionHead["sources"] }) {
  const missing = sources.filter((row) => row.state !== "available");
  if (missing.length === 0) return null;
  return (
    <div className="mb-6 text-[12.5px] leading-relaxed" style={{ color: "var(--ink-4)" }} data-testid="environment-sources">
      Some parts aren&apos;t shown:{" "}
      {missing.map((row, index) => (
        <span key={row.source} data-testid={`source-${row.source}`} data-state={row.state}>
          {index > 0 && "; "}
          {SOURCE_LABELS[row.source]} {SOURCE_STATE_TEXT[row.state as Exclude<SourceState, "available">]}
        </span>
      ))}
      .
    </div>
  );
}

function HealthSkeleton() {
  return (
    <div className="flex flex-col gap-4" aria-busy="true">
      <Skeleton className="h-[76px] w-full rounded-xl" />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {Array.from({ length: 8 }, (_, index) => (
          <Skeleton key={index} className="h-[98px] rounded-xl" />
        ))}
      </div>
      <Skeleton className="h-[220px] w-full rounded-xl" />
    </div>
  );
}
