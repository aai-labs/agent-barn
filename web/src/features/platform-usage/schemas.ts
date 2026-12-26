import { z } from "zod";

export const UsageOwnerSchema = z.object({
  userId: z.string().uuid(),
  email: z.string(),
  fullName: z.string().nullable(),
});

export const UsageOrganizationSchema = z.object({
  organizationId: z.string().uuid(),
  organizationName: z.string(),
  /** False for an Organization deleted since it spent. */
  exists: z.boolean(),
  isTrial: z.boolean(),
  onCredit: z.boolean(),
  owner: UsageOwnerSchema.nullable(),
  periodSpend: z.number(),
  periodCalls: z.number(),
  totalSpend: z.number(),
  lastActivityAt: z.string().nullable(),
  creditPurchasedUsd: z.number(),
  amountPaidUsd: z.number(),
  /** Null when not on credit, or its spend hasn't been observed yet. */
  balanceUsd: z.number().nullable(),
});
export type UsageOrganization = z.infer<typeof UsageOrganizationSchema>;

export const UsageOwnerRowSchema = z.object({
  userId: z.string().uuid(),
  email: z.string(),
  fullName: z.string().nullable(),
  organizations: z.array(z.object({ organizationId: z.string().uuid(), organizationName: z.string() })),
  periodSpend: z.number(),
  totalSpend: z.number(),
});
export type UsageOwnerRow = z.infer<typeof UsageOwnerRowSchema>;

export const PlatformUsageSchema = z.object({
  fromDate: z.string(),
  toDate: z.string(),
  period: z.string().nullable(),
  totals: z.object({
    periodSpend: z.number(),
    periodCalls: z.number(),
    creditSoldUsd: z.number(),
    amountPaidUsd: z.number(),
    balanceUsd: z.number(),
  }),
  organizations: z.array(UsageOrganizationSchema),
  owners: z.array(UsageOwnerRowSchema),
  unattributed: z.object({
    periodSpend: z.number(),
    periodCalls: z.number(),
    totalSpend: z.number(),
  }),
});
export type PlatformUsage = z.infer<typeof PlatformUsageSchema>;

/** The period the page reads; kept in the address. */
export const USAGE_PERIODS = ["month", "30d", "custom"] as const;
export type UsagePeriod = (typeof USAGE_PERIODS)[number];
