import { formatPercent } from "@/features/costs/format";
import { UsageMeter } from "@/features/resource-usage/components/usage-meter";
import { formatBytes } from "@/features/resource-usage/format";

import type { GarageStorage, SourceState, VolumeAllocation, VolumeGroup, VolumeUsage } from "../schemas";
import {
  capacityTone,
  SOURCE_STATE_TEXT,
  TONE_COLOR,
  VOLUME_GROUP_LABELS,
  formatAge,
  notMeasuredText,
  volumeUsageTone,
} from "../utils";
import { AgentLabel, EmptyRow, Section, ExpandableList, StatusDot } from "./section";

const GROUP_COLOR: Record<VolumeGroup, string> = {
  infrastructure: "var(--ink-3)",
  active_agents: "var(--ok)",
  stopped_agents: "var(--ink-4)",
  restore_points: "var(--ink-2)",
  orphaned: "var(--err)",
};

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/**
 * Progress moving restore points from their volumes into Garage. Shown while moves run or
 * anything is left over from them: old volumes kept for the grace period, moves that stopped
 * after their last allowed attempt, or, once new restore points go to Garage, older ones still
 * on a volume. An environment that keeps restore points on volumes has nothing to move.
 */
function TransferLine({ garage }: { garage: GarageStorage }) {
  const toMove = garage.restorePointStorage === "garage" ? garage.restorePointsOnVolumes : 0;
  const pending = toMove + garage.restorePointsMoving + garage.oldVolumesKept + garage.transfersStopped;
  if (!garage.transferEnabled && pending === 0) return null;
  const parts = [
    `${plural(garage.restorePointsOnVolumes, "restore point", "restore points")} on volumes`,
    `${garage.restorePointsMoving} moving`,
    `${plural(garage.oldVolumesKept, "old volume", "old volumes")} kept`,
  ];
  return (
    <>
      <p className="m-0 mt-1" style={{ color: "var(--ink-3)" }} data-testid="garage-transfers">
        Moving into Garage{garage.transferEnabled ? "" : " (off)"}: {parts.join(" · ")}
      </p>
      {garage.transfersStopped > 0 && (
        <p className="m-0 mt-1" style={{ color: "var(--warn)" }} data-testid="garage-transfers-stopped">
          {plural(garage.transfersStopped, "move", "moves")} stopped after the last allowed attempt; these restore
          points stay on their volumes until someone looks.
        </p>
      )}
    </>
  );
}

/**
 * Garage's disk, which agent artifacts and restore point archives share. The figures are its
 * fullest node's, since a write can land on any node.
 */
function GarageCard({ garage, state }: { garage: GarageStorage; state: SourceState | undefined }) {
  const intoGarage = garage.restorePointStorage === "garage";
  const known = garage.totalBytes !== null && garage.availableBytes !== null && garage.usedBytes !== null;
  const refusing = intoGarage && known && (garage.availableBytes ?? 0) <= garage.minFreeBytes;
  return (
    <div className="af-card mt-3 px-4 py-3.5 text-[13px]" data-testid="garage-storage" data-level={garage.level}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="flex items-center gap-2 font-medium" style={{ color: "var(--ink)" }}>
          <StatusDot tone={capacityTone(garage.level)} label={garage.level} />
          Garage
        </span>
        <span className="ml-auto text-[12px]" style={{ color: "var(--ink-4)" }}>
          New restore points go {intoGarage ? "to Garage" : "to a volume each"}
        </span>
      </div>
      {known ? (
        <>
          <p
            className="m-0 mt-1 font-semibold"
            style={{ color: garage.level === "ok" ? "var(--ink)" : TONE_COLOR[capacityTone(garage.level)] }}
            data-testid="garage-usage"
          >
            {formatBytes(garage.usedBytes ?? 0)} of {formatBytes(garage.totalBytes ?? 0)} used ·{" "}
            {formatBytes(garage.availableBytes ?? 0)} free
          </p>
          {garage.ratio !== null && <UsageMeter ratio={garage.ratio} label="Garage disk used" className="mt-2" />}
        </>
      ) : (
        <p className="m-0 mt-1" style={{ color: "var(--ink-3)" }} data-testid="garage-usage">
          {state && state !== "available"
            ? `Free space not shown: ${SOURCE_STATE_TEXT[state]}.`
            : "Free space not shown."}
        </p>
      )}
      <p className="m-0 mt-2" style={{ color: "var(--ink-3)" }} data-testid="garage-restore-points">
        Restore points: {plural(garage.restorePoints, "archive", "archives")} · {formatBytes(garage.restorePointBytes)}
      </p>
      {refusing && (
        <p className="m-0 mt-1" style={{ color: "var(--warn)" }} data-testid="garage-refusing">
          {formatBytes(garage.minFreeBytes)} or less free: new restore points are refused until space is freed.
        </p>
      )}
      <TransferLine garage={garage} />
    </div>
  );
}

/**
 * One volume's used and free space against what its file system holds. A volume with no
 * trustworthy figure says why instead of showing one; a stopped agent's shows the last figure
 * it reported, and when.
 */
function measuredFigures(volume: VolumeUsage) {
  const { level, usedRatio: ratio, usedBytes: used, availableBytes: available, sizeBytes: size } = volume;
  if (level === "not_measured" || ratio === null || used === null || available === null || size === null) {
    return null;
  }
  return { ratio, used, available, size };
}

function VolumeUsageRow({ volume }: { volume: VolumeUsage }) {
  const figures = measuredFigures(volume);
  // A stopped agent's last figure never raises the page, so it doesn't stand out either.
  const tone = volume.lastMeasuredAt ? "muted" : volumeUsageTone(volume.level);
  const color = TONE_COLOR[tone];
  return (
    <li className="px-4 py-2.5 text-[13px]" data-testid="volume-usage" data-level={volume.level} data-tone={tone}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="min-w-0 truncate font-mono text-[12.5px]" style={{ color: "var(--ink)" }}>
          {volume.name}
        </span>
        <span className="min-w-0 text-[12.5px]" style={{ color: "var(--ink-4)" }}>
          {volume.agent?.agentName ? <AgentLabel agent={volume.agent} /> : VOLUME_GROUP_LABELS[volume.group]}
        </span>
        {figures && (
          <span className="ml-auto text-[12px] font-medium" style={{ color }}>
            {formatPercent(figures.ratio)}
          </span>
        )}
      </div>
      {figures ? (
        <>
          <UsageMeter
            ratio={figures.ratio}
            label={`${volume.name} used`}
            className="mt-1.5"
            muted={volume.lastMeasuredAt !== null}
          />
          <p className="m-0 mt-1 text-[12px]" style={{ color: "var(--ink-4)" }}>
            {formatBytes(figures.used)} used · {formatBytes(figures.available)} free of {formatBytes(figures.size)}
            {volume.lastMeasuredAt && ` · measured ${formatAge(volume.lastMeasuredAt)}, while it was running`}
          </p>
        </>
      ) : (
        <p className="m-0 mt-1 text-[12px]" style={{ color: "var(--ink-4)" }}>
          Not measured: {notMeasuredText(volume.notMeasured, volume.group)}.
        </p>
      )}
    </li>
  );
}

/**
 * Every volume claim in the namespace, by what it belongs to. A stopped agent keeps its
 * volume, and an orphaned one is left behind by an agent that no longer exists; both count
 * against the storage quota. Only claims that are not Bound are listed: a Bound orphan is
 * listed with the leftover objects. Restore points kept in Garage have no volume; Garage's own
 * disk is shown below the claims.
 */
export function VolumesPanel({
  volumes,
  attentionTotal,
  usageTotal,
  state,
  garage,
  garageState,
}: {
  volumes: VolumeAllocation;
  attentionTotal: number;
  usageTotal: number;
  state: SourceState | undefined;
  garage: GarageStorage | null;
  garageState: SourceState | undefined;
}) {
  const total = volumes.totalRequestedBytes;
  const groups = volumes.groups.filter((group) => group.claims > 0);
  return (
    <Section
      title="Storage"
      testId="environment-volumes"
      description={
        state === "available"
          ? `${volumes.totalClaims} volume claims requesting ${formatBytes(total)} in all.`
          : undefined
      }
    >
      {groups.length === 0 ? (
        <EmptyRow state={state}>No volume claims in the namespace.</EmptyRow>
      ) : (
        <div className="af-card px-4 py-3.5">
          {total > 0 && (
            <div
              className="mb-3 flex h-2 w-full overflow-hidden rounded-full"
              style={{ background: "var(--bg-soft)" }}
              role="img"
              aria-label="Storage requested by group"
            >
              {groups.map((group) => (
                <div
                  key={group.group}
                  style={{ width: `${(group.requestedBytes / total) * 100}%`, background: GROUP_COLOR[group.group] }}
                />
              ))}
            </div>
          )}
          <dl
            className="m-0 grid gap-x-6 gap-y-2"
            style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(160px, 100%), 1fr))" }}
          >
            {groups.map((group) => (
              <div key={group.group} className="min-w-0" data-testid={`volume-group-${group.group}`}>
                <dt className="flex items-center gap-1.5 text-[12px]" style={{ color: "var(--ink-4)" }}>
                  <span
                    className="inline-block h-2 w-2 rounded-sm"
                    style={{ background: GROUP_COLOR[group.group] }}
                    aria-hidden
                  />
                  {VOLUME_GROUP_LABELS[group.group]}
                </dt>
                <dd className="m-0 text-[14px] font-semibold" style={{ color: "var(--ink)" }}>
                  {formatBytes(group.requestedBytes)}{" "}
                  <span className="text-[12px] font-normal" style={{ color: "var(--ink-4)" }}>
                    · {group.claims} {group.claims === 1 ? "claim" : "claims"}
                  </span>
                </dd>
              </div>
            ))}
          </dl>
        </div>
      )}

      {volumes.usage.length > 0 && (
        <ExpandableList
          total={usageTotal}
          className="mt-3"
          testId="volume-usage-list"
          summary="How full each volume is"
        >
          {volumes.usage.map((volume) => (
            <VolumeUsageRow key={volume.name} volume={volume} />
          ))}
        </ExpandableList>
      )}

      {volumes.attention.length > 0 && (
        <ExpandableList total={attentionTotal} className="mt-3" testId="volume-attention">
          {volumes.attention.map((claim) => (
            <li key={claim.name} className="px-4 py-2.5 text-[13px]">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="min-w-0 truncate font-mono text-[12.5px]" style={{ color: "var(--ink)" }}>
                  {claim.name}
                </span>
                <span className="text-[12px]" style={{ color: "var(--ink-4)" }}>
                  {claim.requestedBytes !== null && formatBytes(claim.requestedBytes)}
                </span>
                <span className="ml-auto text-[12px]" style={{ color: "var(--warn)" }}>
                  {claim.phase ?? "Unknown state"}
                </span>
              </div>
              {/* An orphan's name already carries its id; only a live agent adds anything. */}
              {claim.agent?.agentName && (
                <p className="m-0 mt-1 text-[12.5px]">
                  <AgentLabel agent={claim.agent} />
                </p>
              )}
            </li>
          ))}
        </ExpandableList>
      )}

      {garage && <GarageCard garage={garage} state={garageState} />}
    </Section>
  );
}
