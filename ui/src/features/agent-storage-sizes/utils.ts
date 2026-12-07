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

/** "Large · 20 GiB". */
export function describeStorageSize(size: { name: string; storageBytes: number }): string {
  return `${size.name} · ${formatStorage(size.storageBytes)}`;
}
