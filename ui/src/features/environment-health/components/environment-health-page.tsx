"use client";

import Link from "next/link";
import { CircleAlert, CircleCheck, CircleHelp, TriangleAlert } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";

import { useEnvironmentHealth, useEnvironmentStatus } from "../hooks/use-environment-health";
import type { EnvironmentStatus } from "../schemas";
import { ENVIRONMENT_HEALTH_PATH, healthTone, SECTION_LABELS, TONE_COLOR } from "../utils";
import { CapacityPanel } from "./capacity-panel";
import { HealthFrame, SourcesNotice } from "./health-frame";
import { OverviewSkeleton } from "./health-skeletons";
import { ServicesPanel } from "./services-panel";

const LEVEL_COPY: Record<EnvironmentStatus["level"], { title: string; body: string }> = {
  ok: { title: "Everything is running", body: "Platform services are up and the namespace has room for new agents." },
  warning: { title: "Something needs a look", body: "The platform is running, but some parts need attention." },
  critical: {
    title: "The environment needs attention now",
    body: "A platform service is down, the namespace is nearly full, or a critical alert is firing. New agents may fail to start.",
  },
  unknown: {
    title: "The environment's state is unknown",
    body: "Neither pods nor Deployments could be read, so there is nothing to judge the environment by.",
  },
};

const LEVEL_ICON = { ok: CircleCheck, warning: TriangleAlert, critical: CircleAlert, unknown: CircleHelp };

/**
 * Whether the namespace the platform runs in is healthy, its capacity and its services, for
 * Platform Administrators.
 *
 * Read-only. It reads the Platform's own endpoint, which reads the cluster with the API's
 * service account and carries no cluster text; see the ADR on environment health as Platform
 * Oversight Data. A part the account may not read says so instead of disappearing.
 *
 * The level needs every part, the slow ones included, so it arrives on its own: capacity and
 * services show as soon as they are read, and the banner fills in when the level is known.
 */
export function EnvironmentHealthPage() {
  return (
    <HealthFrame
      part="overview"
      query={useEnvironmentHealth()}
      skeleton={<OverviewSkeleton />}
      lead={<LevelStatus />}
    >
      {(health, states) => (
        <>
          <SourcesNotice sources={health.sources} />
          <CapacityPanel
            lines={health.capacity}
            ceilings={health.ceilings}
            quotaState={states.resource_quotas}
            peakWindowHours={health.peakWindowHours}
          />
          <ServicesPanel
            services={health.services}
            deployed={health.deployed}
            alerts={health.alerts}
            // A Deployment or StatefulSet read either way leaves the list of services worth showing.
            workloadsState={states.stateful_sets === "available" ? "available" : states.deployments}
            monitoringState={states.prometheus}
          />
        </>
      )}
    </HealthFrame>
  );
}

/** The level banner, with its own loading and failure, so it never holds the rest of the overview. */
function LevelStatus() {
  const { health: status, isLoadingHealth, error, refetch } = useEnvironmentStatus();
  if (status) return <LevelBanner level={status.level} attention={status.attention} />;
  if (error && !isLoadingHealth) {
    return (
      <div
        className="af-card mb-4 flex flex-wrap items-center justify-between gap-3 p-4"
        role="alert"
        data-testid="environment-level-error"
      >
        <div className="min-w-0">
          <p className="m-0 text-[15px] font-semibold" style={{ color: "var(--ink)" }}>
            We couldn&apos;t work out the overall level
          </p>
          <p className="m-0 mt-1 text-[13px]" style={{ color: "var(--ink-3)" }}>
            Capacity and services below are still current. Agents, Workloads and Storage show their own parts.
          </p>
        </div>
        <button className="af-btn flex-shrink-0" onClick={() => void refetch()}>
          Try again
        </button>
      </div>
    );
  }
  return (
    <div
      className="af-card mb-4 flex items-start gap-3 p-4"
      role="status"
      aria-busy="true"
      data-testid="environment-level-loading"
    >
      <Skeleton className="mt-0.5 h-5 w-5 flex-shrink-0 rounded-full" />
      <div className="min-w-0 flex-1">
        <p className="m-0 text-[15px] font-semibold" style={{ color: "var(--ink-3)" }}>
          Checking every part of the environment…
        </p>
        <Skeleton className="mt-2 h-3 w-full max-w-sm" />
      </div>
    </div>
  );
}

function LevelBanner({ level, attention }: Pick<EnvironmentStatus, "level" | "attention">) {
  const tone = healthTone(level);
  const Icon = LEVEL_ICON[level];
  const copy = LEVEL_COPY[level];
  return (
    <div
      className="af-card mb-4 flex items-start gap-3 p-4"
      role="status"
      style={{ borderColor: tone === "muted" ? undefined : TONE_COLOR[tone] }}
      data-testid="environment-level"
      data-level={level}
    >
      <Icon size={20} className="mt-0.5 flex-shrink-0" style={{ color: TONE_COLOR[tone] }} />
      <div className="min-w-0">
        <p className="m-0 text-[15px] font-semibold" style={{ color: "var(--ink)" }}>
          {copy.title}
        </p>
        <p className="m-0 mt-1 text-[13px] leading-relaxed" style={{ color: "var(--ink-3)" }}>
          {copy.body}
        </p>
        {attention.length > 0 && (
          <p className="m-0 mt-1 text-[13px]" style={{ color: "var(--ink-3)" }} data-testid="environment-attention">
            Look at{" "}
            {attention.map((section, index) => (
              <span key={section}>
                {index > 0 && ", "}
                <Link
                  href={`${ENVIRONMENT_HEALTH_PATH}/${section}`}
                  className="font-medium underline underline-offset-2"
                  style={{ color: "var(--ink)" }}
                >
                  {SECTION_LABELS[section]}
                </Link>
              </span>
            ))}
            .
          </p>
        )}
      </div>
    </div>
  );
}
