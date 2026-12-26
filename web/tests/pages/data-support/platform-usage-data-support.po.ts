import { Page } from "@playwright/test";

import UserContext from "../../fixtures/user-context.json";

export const USAGE_ORG_A_ID = "aaaa1111-1111-4111-8111-111111111111";
export const USAGE_ORG_B_ID = "bbbb2222-2222-4222-8222-222222222222";
export const USAGE_ORG_GONE_ID = "cccc3333-3333-4333-8333-333333333333";

export const mockPlatformUsage = {
  from_date: "2026-12-01T00:00:00Z",
  to_date: "2026-12-26T00:00:00Z",
  period: null,
  totals: {
    period_spend: 152.5,
    period_calls: 1840,
    credit_sold_usd: 200,
    amount_paid_usd: 210,
    balance_usd: 61.25,
    previous: { period_spend: 122, period_calls: 1500, credit_sold_usd: 0, amount_paid_usd: 0 },
    previous_from_date: "2026-11-06T00:00:00Z",
  },
  organizations: [
    {
      organization_id: USAGE_ORG_A_ID,
      organization_name: "Acme Robotics",
      exists: true,
      is_trial: false,
      on_credit: true,
      owner: { user_id: "11111111-aaaa-4aaa-8aaa-111111111111", email: "ada@acme.test", full_name: "Ada Lovelace" },
      period_spend: 120,
      previous_period_spend: 90,
      period_calls: 1500,
      total_spend: 340.5,
      last_activity_at: "2026-12-25T10:00:00Z",
      credit_granted_usd: 400,
      credit_purchased_usd: 200,
      amount_paid_usd: 210,
      balance_usd: 61.25,
    },
    {
      organization_id: USAGE_ORG_B_ID,
      organization_name: "Bright, Ltd",
      exists: true,
      is_trial: true,
      on_credit: false,
      owner: { user_id: "22222222-bbbb-4bbb-8bbb-222222222222", email: "bo@bright.test", full_name: null },
      period_spend: 30,
      previous_period_spend: 0,
      period_calls: 300,
      total_spend: 30,
      last_activity_at: "2026-12-20T10:00:00Z",
      credit_granted_usd: null,
      credit_purchased_usd: 0,
      amount_paid_usd: 0,
      balance_usd: null,
    },
    {
      organization_id: USAGE_ORG_GONE_ID,
      organization_name: "Old Org",
      exists: false,
      is_trial: false,
      on_credit: false,
      owner: null,
      period_spend: 0,
      previous_period_spend: 4,
      period_calls: 0,
      total_spend: 12,
      last_activity_at: "2026-09-01T10:00:00Z",
      credit_granted_usd: null,
      credit_purchased_usd: 0,
      amount_paid_usd: 0,
      balance_usd: null,
    },
  ],
  owners: [
    {
      user_id: "11111111-aaaa-4aaa-8aaa-111111111111",
      email: "ada@acme.test",
      full_name: "Ada Lovelace",
      organizations: [{ organization_id: USAGE_ORG_A_ID, organization_name: "Acme Robotics" }],
      period_spend: 120,
      previous_period_spend: 90,
      total_spend: 340.5,
    },
    {
      user_id: "22222222-bbbb-4bbb-8bbb-222222222222",
      email: "bo@bright.test",
      full_name: null,
      organizations: [{ organization_id: USAGE_ORG_B_ID, organization_name: "Bright, Ltd" }],
      period_spend: 30,
      previous_period_spend: 0,
      total_spend: 30,
    },
  ],
  unattributed: { period_spend: 2.5, period_calls: 40, total_spend: 7 },
};

const MONTHS = Array.from({ length: 12 }, (_, index) => {
  const month = new Date(Date.UTC(2026, index, 1));
  return month.toISOString();
});

export const mockMonthlyUsage = {
  months: MONTHS,
  totals: [0, 0, 0, 0, 0, 10, 25, 40, 60, 90, 130, 152.5],
  series: [
    {
      key: USAGE_ORG_A_ID,
      label: "Acme Robotics",
      organization_id: USAGE_ORG_A_ID,
      spend: [0, 0, 0, 0, 0, 10, 20, 30, 45, 70, 100, 120],
    },
    {
      key: USAGE_ORG_B_ID,
      label: "Bright, Ltd",
      organization_id: USAGE_ORG_B_ID,
      spend: [0, 0, 0, 0, 0, 0, 5, 8, 12, 15, 25, 30],
    },
    {
      key: "unattributed",
      label: "Unattributed",
      organization_id: null,
      spend: [0, 0, 0, 0, 0, 0, 0, 2, 3, 5, 5, 2.5],
    },
  ],
};

export const mockOrganizationDetail = {
  from_date: "2026-12-01T00:00:00Z",
  to_date: "2026-12-26T00:00:00Z",
  period: null,
  organization: mockPlatformUsage.organizations[0],
  created_at: "2026-05-14T09:00:00Z",
  tier_name: "Team",
  live_agents: 3,
  members: 4,
  monthly: {
    months: MONTHS,
    totals: [0, 0, 0, 0, 0, 10, 20, 30, 45, 70, 100, 120],
    series: [
      {
        key: "agent-sales",
        label: "Sales Agent",
        organization_id: null,
        spend: [0, 0, 0, 0, 0, 10, 15, 20, 30, 50, 70, 90],
      },
      {
        key: "name:Agent Memory",
        label: "Agent Memory",
        organization_id: null,
        spend: [0, 0, 0, 0, 0, 0, 5, 10, 15, 20, 30, 30],
      },
    ],
  },
  agents: [
    {
      agent_id: "dddd4444-4444-4444-8444-444444444444",
      agent_name: "Sales Agent",
      period_spend: 90,
      previous_period_spend: 60,
      calls: 1100,
    },
    { agent_id: null, agent_name: "Agent Memory", period_spend: 30, previous_period_spend: 30, calls: 400 },
  ],
  models: [
    { model: "openrouter/anthropic/claude-sonnet-5.6", period_spend: 100, calls: 900 },
    { model: "openrouter/openai/gpt-5-mini", period_spend: 20, calls: 600 },
  ],
  credit_history: [
    { kind: "purchase", credit_usd: 200, amount_paid_usd: 210, created_at: "2026-12-02T10:00:00Z" },
    { kind: "trial", credit_usd: 200, amount_paid_usd: null, created_at: "2026-05-14T09:00:00Z" },
  ],
};

/** The signed-in user as a Platform Viewer: no Platform Privilege, and no Membership. */
export const viewerUserContext = {
  ...UserContext,
  is_platform_admin: false,
  is_platform_viewer: true,
  organization_users: [],
};

export class PlatformUsageDataSupport {
  constructor(private page: Page) {}

  /** Answers the Usage read; returns the query string of every request it saw. */
  async interceptGetUsage({ status = 200, body = mockPlatformUsage }: { status?: number; body?: unknown } = {}) {
    const requests: URLSearchParams[] = [];
    await this.page.route("**/api/v1/platform/usage?*", async (route) => {
      requests.push(new URL(route.request().url()).searchParams);
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status === 200 ? body : { detail: "Refused" }),
      });
    });
    return requests;
  }

  async interceptGetMonthlyUsage({ status = 200, body = mockMonthlyUsage }: { status?: number; body?: unknown } = {}) {
    await this.page.route("**/api/v1/platform/usage/monthly", async (route) => {
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status === 200 ? body : { detail: "Refused" }),
      });
    });
  }

  async interceptGetOrganizationUsage({
    status = 200,
    body = mockOrganizationDetail,
  }: { status?: number; body?: unknown } = {}) {
    await this.page.route("**/api/v1/platform/usage/organizations/*", async (route) => {
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status === 200 ? body : { detail: "Organization not found" }),
      });
    });
  }

  /** Both reads every Usage page makes. */
  async interceptUsagePages() {
    await this.interceptGetMonthlyUsage();
    return this.interceptGetUsage();
  }
}
