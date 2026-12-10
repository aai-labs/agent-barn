import { Page } from "@playwright/test";

export const ORG_A_ID = "22222222-2222-4222-8222-222222222222";
export const ORG_B_ID = "33333333-3333-4333-8333-333333333333";
export const OWNER_ID = "44444444-4444-4444-8444-444444444444";
export const MEMBER_ID = "55555555-5555-4555-8555-555555555555";

export function org(overrides: Record<string, unknown> = {}) {
  return {
    id: ORG_A_ID,
    created_at: "2024-01-01T00:00:00Z",
    updated_at: "2024-01-01T00:00:00Z",
    name: "AAI Labs",
    description: "Starter organization",
    is_default: false,
    owner_email: "owner@example.com",
    owner_name: "Grace Hopper",
    allowed_models: ["*"],
    ...overrides,
  };
}

export function agentSettings(overrides: Record<string, unknown> = {}) {
  return {
    default_model: null,
    effective_default_model: "litellm/openrouter/z-ai/glm-5.2",
    default_model_source: "platform",
    inheriting_agent_count: 2,
    override_agent_count: 1,
    default_agent_llm_budget_usd: null,
    effective_default_agent_llm_budget_usd: 25,
    // Distinct from the model counts above, so each can be asserted unambiguously.
    budget_inheriting_agent_count: 4,
    budget_override_agent_count: 0,
    can_manage_llm_budget: true,
    idle_autostop_enabled: null,
    idle_autostop_days: null,
    effective_idle_autostop_enabled: true,
    effective_idle_autostop_days: 7,
    platform_idle_autostop_enabled: true,
    platform_idle_autostop_days: 7,
    volume_alerts_enabled: null,
    effective_volume_alerts_enabled: true,
    updated_at: null,
    ...overrides,
  };
}

/** The organization's own view of its spend limit, as GET /llm-budget returns it. */
export function organizationLlmBudget(overrides: Record<string, unknown> = {}) {
  return {
    state: "ok",
    limit_usd: 100,
    ceiling_usd: 100,
    own_limit_usd: null,
    window: "30d",
    spend_usd: 12.5,
    renews_at: "2026-10-01T00:00:00Z",
    can_manage: true,
    ...overrides,
  };
}

function platformOrg(overrides: Record<string, unknown> = {}) {
  return {
    id: ORG_A_ID,
    created_at: "2024-01-01T00:00:00Z",
    updated_at: "2024-01-01T00:00:00Z",
    name: "AAI Labs",
    description: "Starter organization",
    owner_email: "owner@example.com",
    owner_name: "Grace Hopper",
    ...overrides,
  };
}

export const DEFAULT_MEMBERS = [
  {
    user_id: OWNER_ID,
    email: "owner@example.com",
    full_name: "Grace Hopper",
    role: "OWNER",
    is_pending: false,
  },
  {
    user_id: MEMBER_ID,
    email: "ada@example.com",
    full_name: "Ada Lovelace",
    role: "MEMBER",
    is_pending: false,
  },
];

/**
 * Route mocks for the organization + membership APIs. Handlers guard on HTTP method and
 * fall back when it doesn't match, so registration order (generic first, specific last)
 * lets Playwright's last-wins routing resolve overlapping globs correctly.
 */
export class OrganizationDataSupport {
  constructor(private page: Page) {}

  async interceptListOrganizations({
    items,
    pages,
    status = 200,
    detail = "Unable to load organizations",
  }: {
    items?: unknown[];
    pages?: unknown[][];
    status?: number;
    detail?: string;
  } = {}) {
    const list = items ?? [platformOrg()];
    await this.page.route("**/api/v1/platform/organizations?*", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const page = Number(new URL(route.request().url()).searchParams.get("page") ?? "1");
      const pageSize = Number(new URL(route.request().url()).searchParams.get("page_size") ?? "200");
      const pageItems = pages?.[page - 1] ?? list;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          status >= 400
            ? { detail, page: 1, page_size: 200, total: 0, items: [] }
            : { page, page_size: pageSize, total: pages?.flat().length ?? list.length, items: pageItems },
        ),
      });
    });
  }

  async interceptGetPlatformOrganization({
    organizationId = ORG_A_ID,
    organization,
    status = 200,
    detail = "Organization not found",
  }: {
    organizationId?: string;
    organization?: unknown;
    status?: number;
    detail?: string;
  } = {}) {
    await this.page.route(`**/api/v1/platform/organizations/${organizationId}`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          status >= 400
            ? { detail }
            : (organization ?? {
                id: ORG_A_ID,
                created_at: "2024-01-01T00:00:00Z",
                updated_at: "2024-01-01T00:00:00Z",
                name: "AAI Labs",
                description: "Starter organization",
                owner_user_id: OWNER_ID,
                owner_email: "owner@example.com",
                owner_name: "Grace Hopper",
                creator_user_id: OWNER_ID,
                creator_email: "owner@example.com",
                creator_name: "Grace Hopper",
              }),
        ),
      });
    });
  }

  async interceptGetOrganizationLlmBudget({
    organizationId = ORG_A_ID,
    budget,
    status = 200,
  }: {
    organizationId?: string;
    budget?: unknown;
    status?: number;
  } = {}) {
    await this.page.route(
      `**/api/v1/organizations/${organizationId}/llm-budget`,
      async (route) => {
        if (route.request().method() !== "GET") {
          await route.fallback();
          return;
        }
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify(status >= 400 ? { detail: "Forbidden" } : (budget ?? organizationLlmBudget())),
        });
      },
    );
  }

  /** Captures what the organization's own-limit PUT sent, answering with `budget`. */
  async interceptSetOrganizationOwnLlmBudget({
    organizationId = ORG_A_ID,
    budget,
    status = 200,
    detail = "Unable to save the spend limit",
  }: {
    organizationId?: string;
    budget?: unknown;
    status?: number;
    detail?: string;
  } = {}) {
    const requests: unknown[] = [];
    await this.page.route(`**/api/v1/organizations/${organizationId}/llm-budget`, async (route) => {
      if (route.request().method() !== "PUT") {
        await route.fallback();
        return;
      }
      requests.push(route.request().postDataJSON());
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (budget ?? organizationLlmBudget())),
      });
    });
    return requests;
  }

  async interceptGetOrganizationLlmCoverage({
    organizationId = ORG_A_ID,
    coverage,
    status = 200,
  }: {
    organizationId?: string;
    coverage?: unknown;
    status?: number;
  } = {}) {
    await this.page.route(
      `**/api/v1/platform/organizations/${organizationId}/llm-budget/coverage`,
      async (route) => {
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify(
            status >= 400
              ? { detail: "Coverage unavailable" }
              : (coverage ?? { total_agents: 0, enrolled_agents: 0, uncovered: [], newly_enrolled: 0 }),
          ),
        });
      },
    );
  }

  async interceptEnrollOrganizationLlmKeys({
    organizationId = ORG_A_ID,
    coverage,
    status = 200,
  }: {
    organizationId?: string;
    coverage?: unknown;
    status?: number;
  } = {}) {
    const calls: string[] = [];
    await this.page.route(
      `**/api/v1/platform/organizations/${organizationId}/llm-budget/enroll`,
      async (route) => {
        calls.push(route.request().method());
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify(
            status >= 400
              ? { detail: "LiteLLM is not configured for this deployment" }
              : (coverage ?? { total_agents: 2, enrolled_agents: 2, uncovered: [], newly_enrolled: 2 }),
          ),
        });
      },
    );
    return calls;
  }

  /** Captures the PUT body so a test can assert what the card actually sent. */
  async interceptSetPlatformOrganizationLlmBudget({
    organizationId = ORG_A_ID,
    organization,
    status = 200,
  }: {
    organizationId?: string;
    organization?: unknown;
    status?: number;
  } = {}) {
    const requests: unknown[] = [];
    await this.page.route(
      `**/api/v1/platform/organizations/${organizationId}/llm-budget`,
      async (route) => {
        if (route.request().method() !== "PUT") {
          await route.fallback();
          return;
        }
        requests.push(route.request().postDataJSON());
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify(status >= 400 ? { detail: "Proxy unavailable" } : organization),
        });
      },
    );
    return requests;
  }

  async interceptGetPlatformOrganizationMembers({
    organizationId = ORG_A_ID,
    members,
    status = 200,
    detail = "Unable to load members",
  }: {
    organizationId?: string;
    members?: unknown[];
    status?: number;
    detail?: string;
  } = {}) {
    await this.page.route(`**/api/v1/platform/organizations/${organizationId}/members*`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const items = members ?? DEFAULT_MEMBERS;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          status >= 400
            ? { detail, page: 1, page_size: 20, total: 0, items: [] }
            : { page: 1, page_size: 20, total: items.length, items },
        ),
      });
    });
  }

  async interceptCreateOrganization({
    success = true,
    status = 201,
    detail = "You can create up to 5 organizations",
    result,
  }: {
    success?: boolean;
    status?: number;
    detail?: string;
    result?: unknown;
  } = {}) {
    await this.page.route("**/api/v1/organizations", async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      if (!success) {
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify({ detail }),
        });
        return;
      }
      const request = route.request().postDataJSON() as {
        name?: string;
        description?: string;
      };
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          result ??
            org({
              id: ORG_B_ID,
              name: request.name ?? "New Org",
              description: request.description ?? null,
              owner_email: "owner-a@example.com",
              owner_name: "Grace Hopper",
            }),
        ),
      });
    });
  }

  async interceptGetOrganization({
    organization,
    status = 200,
    detail = "Organization not found",
  }: {
    organization?: unknown;
    status?: number;
    detail?: string;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (organization ?? org())),
      });
    });
  }

  async interceptRenameOrganization({ status = 200, detail = "Unable to rename organization" }: { status?: number; detail?: string } = {}) {
    const state = { name: "AAI Labs", payload: undefined as unknown };
    await this.page.route(`**/api/v1/organizations/${ORG_A_ID}`, async (route) => {
      const method = route.request().method();
      if (method === "PATCH") {
        state.payload = route.request().postDataJSON();
        // A PATCH sends only what changed; an allowed-models save carries no name.
        const name = (state.payload as { name?: string }).name;
        if (status < 400 && name !== undefined) state.name = name;
        // As the API does: a PATCH reads the Organization's own Bot limit, null when it
        // follows its Tier's or the default; only the GET fills in the limit in force.
        await route.fulfill({
          status,
          json: status >= 400 ? { detail } : org({ name: state.name, bot_limit: null }),
        });
      } else if (method === "GET") {
        await route.fulfill({ json: org({ name: state.name, bot_limit: 5 }) });
      } else {
        await route.fallback();
      }
    });
    return state;
  }

  async interceptAgentSettings({
    settings,
    status = 200,
    detail = "Unable to load Agent settings",
  }: {
    settings?: Record<string, unknown>;
    status?: number;
    detail?: string;
  } = {}) {
    let current = { ...agentSettings(), ...(settings ?? {}) };
    await this.page.route("**/api/v1/organizations/*/agent-settings", async (route) => {
      const method = route.request().method();
      if (method !== "GET" && method !== "PUT") {
        await route.fallback();
        return;
      }
      if (status >= 400) {
        await route.fulfill({ status, contentType: "application/json", body: JSON.stringify({ detail }) });
        return;
      }
      if (method === "PUT") {
        // Mirror the server: each setting sent becomes the organization's own choice,
        // and one left out of the body is left alone.
        const body = JSON.parse(route.request().postData() ?? "{}");
        if ("default_model" in body) {
          const chosen = body.default_model ?? null;
          current = {
            ...current,
            default_model: chosen,
            default_model_source: chosen ? "organization" : "platform",
            effective_default_model: chosen ?? current.effective_default_model,
          };
        }
        if ("default_agent_llm_budget_usd" in body) {
          const amount = body.default_agent_llm_budget_usd;
          current = {
            ...current,
            default_agent_llm_budget_usd: amount,
            effective_default_agent_llm_budget_usd: amount ?? 25,
          };
        }
        if ("volume_alerts_enabled" in body) {
          // Null turns them back on: they are on until an organization turns them off.
          current = {
            ...current,
            volume_alerts_enabled: body.volume_alerts_enabled,
            effective_volume_alerts_enabled: body.volume_alerts_enabled !== false,
          };
        }
        if ("idle_autostop_enabled" in body) current = { ...current, idle_autostop_enabled: body.idle_autostop_enabled };
        if ("idle_autostop_days" in body) current = { ...current, idle_autostop_days: body.idle_autostop_days };
        // While the platform has it on, it is on, for at most the platform's days.
        const platformOn = current.platform_idle_autostop_enabled as boolean;
        const platformDays = current.platform_idle_autostop_days as number;
        const days = (current.idle_autostop_days as number | null) ?? platformDays;
        current = {
          ...current,
          effective_idle_autostop_enabled: platformOn || current.idle_autostop_enabled === true,
          effective_idle_autostop_days: platformOn ? Math.min(days, platformDays) : days,
        };
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(current),
      });
    });
  }

  /** Idle autostop for the platform: reads return the current value, writes store theirs. */
  async interceptPlatformIdleAutostop({
    enabled = true,
    maxIdleDays = 7,
  }: { enabled?: boolean; maxIdleDays?: number } = {}) {
    const requests: Record<string, unknown>[] = [];
    let current = { enabled, max_idle_days: maxIdleDays, updated_at: null as string | null };
    await this.page.route("**/api/v1/platform/settings/idle-autostop", async (route) => {
      if (route.request().method() === "PUT") {
        const body = route.request().postDataJSON() as Record<string, unknown>;
        requests.push(body);
        current = { ...current, ...body, updated_at: "2026-12-08T09:00:00Z" } as typeof current;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(current) });
    });
    return { requests };
  }

  async interceptDeleteOrganization({
    success = true,
    status = 409,
    detail = "The default organization cannot be deleted",
  }: {
    success?: boolean;
    status?: number;
    detail?: string;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*", async (route) => {
      if (route.request().method() !== "DELETE") {
        await route.fallback();
        return;
      }
      if (!success) {
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify({ detail }),
        });
        return;
      }
      await route.fulfill({ status: 204 });
    });
  }

  async interceptGetMembers({
    members,
    status = 200,
    detail = "Unable to load members",
  }: {
    members?: unknown[];
    status?: number;
    detail?: string;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/members*", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const source = members ?? DEFAULT_MEMBERS;
      const params = new URL(route.request().url()).searchParams;
      const search = params.get("search")?.toLowerCase();
      const limit = params.get("limit");
      let items =
        search && !members
          ? (source as typeof DEFAULT_MEMBERS).filter(
              (m) =>
                m.full_name?.toLowerCase().includes(search) ||
                m.email.toLowerCase().includes(search),
            )
          : source;
      if (limit) items = items.slice(0, Number(limit));
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : items),
      });
    });
  }

  async interceptAddMember({
    success = true,
    status = 201,
    detail = "User is already part of organization",
    result,
  }: {
    success?: boolean;
    status?: number;
    detail?: string;
    result?: unknown;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/members", async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      if (!success) {
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify({ detail }),
        });
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          result ?? {
            member: {
              user_id: "66666666-6666-4666-8666-666666666666",
              email: "teammate@example.com",
              full_name: null,
              role: "MEMBER",
              is_pending: true,
            },
            // The link goes only to the invitee's inbox; the API never returns it.
            invite_link: null,
          },
        ),
      });
    });
  }

  async interceptChangeMemberRole({ success = true } = {}) {
    await this.page.route(
      "**/api/v1/organizations/*/members/*",
      async (route) => {
        if (route.request().method() !== "PATCH") {
          await route.fallback();
          return;
        }
        await route.fulfill({
          status: success ? 200 : 403,
          contentType: "application/json",
          body: JSON.stringify(
            success
              ? {
                  user_id: MEMBER_ID,
                  email: "ada@example.com",
                  full_name: "Ada Lovelace",
                  role: "ADMIN",
                  is_pending: false,
                }
              : { detail: "You don't have permission" },
          ),
        });
      },
    );
  }

  async interceptRemoveMember({ success = true } = {}) {
    await this.page.route(
      "**/api/v1/organizations/*/members/*",
      async (route) => {
        if (route.request().method() !== "DELETE") {
          await route.fallback();
          return;
        }
        if (!success) {
          await route.fulfill({
            status: 403,
            contentType: "application/json",
            body: JSON.stringify({ detail: "You don't have permission" }),
          });
          return;
        }
        await route.fulfill({ status: 204 });
      },
    );
  }

  async interceptSetPassword({
    success = true,
    status = 400,
    detail = "This invite link is invalid or has expired.",
  }: {
    success?: boolean;
    status?: number;
    detail?: string;
  } = {}) {
    await this.page.route("**/api/v1/auth/set-password", async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      if (!success) {
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify({ detail }),
        });
        return;
      }
      await route.fulfill({ status: 204 });
    });
  }
}
