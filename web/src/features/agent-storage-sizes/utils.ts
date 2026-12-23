import { meterTone } from "@/features/resource-usage/utils";
import { ApiError } from "@/shared/api/error/errors";

export const agentStorageSizesKey = {
  /** Platform data: no Organization's cache is its. */
  platform: ["platform", "agent-storage-sizes"] as const,
  /** The catalog with one Organization's Agent counts; under `platform`, so catalog writes refresh it. */
  platformForOrganization: (organizationId: string) => ["platform", "agent-storage-sizes", organizationId] as const,
  /** What every Organization may choose: catalog writes refresh them all. */
  organizations: ["organization-agent-storage-sizes"] as const,
  /** What one Organization may choose; keyed by it, so switching Organization never reuses another's. */
  organization: (organizationId: string) => ["organization-agent-storage-sizes", organizationId] as const,
  /** Whether the platform's storage holds Agents to their size: a deploy setting. */
  enforcement: ["platform", "agent-storage-enforcement"] as const,
};

export const GIB = 1024 ** 3;

// The API's bound, so the dialog refuses what the API would.
export const MAX_STORAGE_GIB = 1024;

/** "20 GiB". Sizes are always whole GiB. */
export function formatStorage(bytes: number): string {
  return `${Math.round(bytes / GIB)} GiB`;
}

/** How full an Agent's storage was when last measured, at the meters' thresholds: "warning"
 *  from 75%, "critical" from 90%, as its emails and the Environment health page say. */
export type StorageUsage = {
  usedBytes: number;
  totalBytes: number;
  percent: number;
  level: "ok" | "warning" | "critical";
};

export function storageUsage(agent: {
  volumeUsedBytes: number | null;
  volumeAvailableBytes: number | null;
}): StorageUsage | null {
  const { volumeUsedBytes: used, volumeAvailableBytes: available } = agent;
  if (used === null || available === null || used + available <= 0) return null;
  const ratio = used / (used + available);
  const tone = meterTone(ratio);
  const level = tone === "err" ? "critical" : tone === "warn" ? "warning" : "ok";
  const percent = Math.round(ratio * 100);
  return {
    usedBytes: used,
    totalBytes: used + available,
    // Just under the critical level rounds to 90%; a warning never shows the critical figure.
    percent: level === "warning" ? Math.min(percent, 89) : percent,
    level,
  };
}

/** "Large · 20 GiB". */
export function describeStorageSize(size: { name: string; storageBytes: number }): string {
  return `${size.name} · ${formatStorage(size.storageBytes)}`;
}

/** "300 MiB", "4.5 GiB": how much an Agent's files take, which is rarely whole GiB. */
export function formatFileSize(bytes: number): string {
  if (bytes >= GIB) return `${Number((bytes / GIB).toFixed(1))} GiB`;
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MiB`;
}

/**
 * What a smaller size needs confirmed: what the Agent has now, what its files last took and when,
 * and the most they may take for the move to go ahead, as the API reckons what the size holds.
 */
export type StorageMoveRequired = {
  provisionedStorageBytes: number;
  contentBytes: number | null;
  contentMeasuredAt: string | null;
  fitLimitBytes: number | null;
};

/**
 * The API's answer to a size smaller than the Agent has, when its files were not asked to move:
 * what the confirmation shows. Null for any other error.
 */
export function storageMoveRequired(error: unknown): StorageMoveRequired | null {
  if (!(error instanceof ApiError) || error.code !== "STORAGE_MOVE_REQUIRED") return null;
  const detail = error.details?.detail;
  return {
    provisionedStorageBytes: Number(detail?.provisioned_storage_bytes ?? 0),
    contentBytes: typeof detail?.content_bytes === "number" ? detail.content_bytes : null,
    contentMeasuredAt: typeof detail?.content_measured_at === "string" ? detail.content_measured_at : null,
    fitLimitBytes: typeof detail?.fit_limit_bytes === "number" ? detail.fit_limit_bytes : null,
  };
}
