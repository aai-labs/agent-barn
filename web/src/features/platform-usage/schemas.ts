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
  /** Spend in the window of the same length just before the period. */
  previousPeriodSpend: z.number(),
  periodCalls: z.number(),
  totalSpend: z.number(),
  lastActivityAt: z.string().nullable(),
  /** Everything granted (the ledger's sum); null when not on credit. */
  creditGrantedUsd: z.number().nullable(),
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
  previousPeriodSpend: z.number(),
  totalSpend: z.number(),
});
export type UsageOwnerRow = z.infer<typeof UsageOwnerRowSchema>;

const PeriodTotalsSchema = z.object({
  periodSpend: z.number(),
  periodCalls: z.number(),
  creditSoldUsd: z.number(),
  amountPaidUsd: z.number(),
});

export const PlatformUsageSchema = z.object({
  fromDate: z.string(),
  toDate: z.string(),
  period: z.string().nullable(),
  totals: PeriodTotalsSchema.extend({
    balanceUsd: z.number(),
    /** The window of the same length just before this one. */
    previous: PeriodTotalsSchema,
    previousFromDate: z.string(),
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

export const MonthlyUsageSchema = z.object({
  /** First instant of each UTC month, oldest first, ending with the month in progress. */
  months: z.array(z.string()),
  totals: z.array(z.number()),
  series: z.array(
    z.object({
      /** An Organization's id, `other` or `unattributed`. */
      key: z.string(),
      label: z.string(),
      organizationId: z.string().uuid().nullable().optional(),
      spend: z.array(z.number()),
    }),
  ),
});
export type MonthlyUsage = z.infer<typeof MonthlyUsageSchema>;

export const OrganizationDetailSchema = z.object({
  fromDate: z.string(),
  toDate: z.string(),
  period: z.string().nullable(),
  organization: UsageOrganizationSchema,
  createdAt: z.string().nullable(),
  tierName: z.string().nullable(),
  liveAgents: z.number(),
  members: z.number(),
  monthly: MonthlyUsageSchema,
  agents: z.array(
    z.object({
      /** Null for spend without an Agent, named by its records (Agent Memory, Template checks). */
      agentId: z.string().uuid().nullable(),
      agentName: z.string(),
      periodSpend: z.number(),
      previousPeriodSpend: z.number(),
      calls: z.number(),
    }),
  ),
  models: z.array(z.object({ model: z.string(), periodSpend: z.number(), calls: z.number() })),
  creditHistory: z.array(
    z.object({
      kind: z.string(),
      creditUsd: z.number(),
      amountPaidUsd: z.number().nullable(),
      createdAt: z.string(),
    }),
  ),
});
export type OrganizationDetail = z.infer<typeof OrganizationDetailSchema>;
