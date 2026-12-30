import { createQueryKeyStructure } from "@/shared/query-keys";

const baseKey = createQueryKeyStructure("network-access");

export const networkAccessKey = {
  ...baseKey,
  settings: (organizationId: string) => [...baseKey.all, "settings", organizationId] as const,
  destinations: (organizationId: string) => [...baseKey.all, "destinations", organizationId] as const,
};
