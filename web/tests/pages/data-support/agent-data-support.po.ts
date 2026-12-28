import { Page, type Request, type Route } from "@playwright/test";

export const MOCK_AGENT_ID = "33333333-3333-4333-8333-333333333333";
export const MOCK_TEMPLATE_ID = "44444444-4444-4444-8444-444444444444";
export const MOCK_TEMPLATE_KEY = "tpl-8f3a91c2d4e7";
export const MOCK_ORG_ID = "22222222-2222-4222-8222-222222222222";

export const MOCK_VIEWER_ROLE_ID = "77777777-0000-4000-8000-000000000001";
export const MOCK_EDITOR_ROLE_ID = "77777777-0000-4000-8000-000000000002";
export const MOCK_OWNER_ROLE_ID = "77777777-0000-4000-8000-000000000003";
export const MOCK_MEMBER_USER_ID = "88888888-8888-4888-8888-888888888888";
export const MOCK_ELIGIBLE_USER_ID = "99999999-9999-4999-8999-999999999999";

export const mockAccessRoles = [
  {
    id: MOCK_VIEWER_ROLE_ID,
    name: "VIEWER",
    permissions: ["agent.read", "activity.read", "cost.read"],
    is_locked: true,
  },
  {
    id: MOCK_EDITOR_ROLE_ID,
    name: "EDITOR",
    permissions: [
      "agent.read",
      "activity.read",
      "cost.read",
      "agent.update",
      "agent.lifecycle.manage",
      "agent.secret.manage",
    ],
    is_locked: true,
  },
  {
    id: MOCK_OWNER_ROLE_ID,
    name: "OWNER",
    permissions: [
      "agent.read",
      "activity.read",
      "cost.read",
      "agent.update",
      "agent.lifecycle.manage",
      "agent.secret.manage",
      "agent.delete",
      "agent.access.manage",
    ],
    is_locked: true,
  },
];

export const mockAssignedMember = {
  user_id: MOCK_MEMBER_USER_ID,
  email: "member@example.com",
  full_name: "Ada Lovelace",
  organization_role: "MEMBER",
  is_pending: false,
  is_creator: false,
  access_role: mockAccessRoles[0],
};

export const mockEligibleCandidate = {
  user_id: MOCK_ELIGIBLE_USER_ID,
  email: "grace@example.com",
  full_name: "Grace Hopper",
  organization_role: "MEMBER",
  is_pending: false,
  is_creator: false,
};

export const mockGeneralAccessRestricted = { role: null };
export const mockGeneralAccessAll = { role: mockAccessRoles[0] };

export const mockShareSettingsRestricted = {
  general_access: mockGeneralAccessRestricted,
  assignments: [mockAssignedMember],
};

export const mockShareSettingsAll = {
  general_access: mockGeneralAccessAll,
  assignments: [mockAssignedMember],
};

export const mockAgentAllowedActions = [
  "agent.read",
  "agent.update",
  "agent.delete",
  "agent.lifecycle.manage",
  "agent.access.manage",
  "agent.secret.manage",
  "activity.read",
  "cost.read",
];

export const mockAgent = {
  id: MOCK_AGENT_ID,
  name: "Maya",
  status: "RUNNING",
  agent_type: "openclaw",
  organization_id: MOCK_ORG_ID,
  template_key: MOCK_TEMPLATE_KEY,
  template_version: 1,
  model: "litellm/gpt-5-mini",
  model_source: "override",
  effective_model: "litellm/gpt-5-mini",
  // Started on what it resolves to, so the default fixture reports nothing pending.
  running_model: "litellm/gpt-5-mini",
  pending_model: "",
  // Started on the current platform code, so the default fixture offers no update.
  update_available: false,
  approval_mode: "auto",
  secrets: [],
  skills: [],
  configured_platform_keys: ["slack", "discord"],
  allowed_actions: mockAgentAllowedActions,
  creator: { id: MOCK_MEMBER_USER_ID, full_name: "Tommy", email: "tommy@example.com" },
  last_message_at: "2026-05-14T09:14:00Z",
  last_activity_at: "2026-05-14T09:14:00Z",
  created_at: "2026-03-14T00:00:00Z",
  updated_at: "2026-05-14T09:14:00Z",
};

export const mockAgentLlmBudget = {
  limit_usd: 25,
  own_limit_usd: null,
  source: "default",
  default_limit_usd: 25,
  organization_limit_usd: 100,
  window: "30d",
  state: "ok",
  spend_usd: 7.5,
  renews_at: "2026-10-01T00:00:00Z",
  can_manage: true,
};

export const mockAgentLlmBudgetRows = [
  {
    agent_id: "33333333-3333-4333-8333-333333333333",
    agent_name: "Support Bot",
    limit_usd: 25,
    own_limit_usd: null,
    source: "default",
    state: "ok",
    spend_usd: 7.5,
  },
  {
    agent_id: "44444444-4444-4444-8444-000000000002",
    agent_name: "Research Bot",
    limit_usd: 60,
    own_limit_usd: 60,
    source: "agent",
    state: "exhausted",
    spend_usd: 60.2,
  },
];

// --- Activity ---------------------------------------------------------------
//
// Modelled on the case the tab exists to catch: a heartbeat waking every half
// hour, resending a huge context, with nobody in the conversation.

export const mockActivityBackgroundTrigger = {
  trigger: "background",
  wakes: 8,
  calls: 32,
  spend: 51.55,
  prompt_tokens: 3_700_000,
};

export const mockActivityUserTrigger = {
  trigger: "user",
  wakes: 0,
  calls: 0,
  spend: 0,
  prompt_tokens: 0,
};

export const mockAgentActivitySummary = {
  agent_id: MOCK_AGENT_ID,
  period: null,
  from_date: "2026-09-10T00:00:00Z",
  to_date: "2026-09-17T00:00:00Z",
  granularity: "day",
  totals: {
    calls: 32,
    wakes: 8,
    spend: 51.55,
    prompt_tokens: 3_700_000,
    completion_tokens: 82_000,
  },
  prompt_tokens_per_call: { avg: 77_000, median: 81_600, p95: 121_400, max: 128_900 },
  by_trigger: [mockActivityUserTrigger, mockActivityBackgroundTrigger],
  by_bucket: [
    {
      bucket: "2026-09-10T00:00:00Z",
      calls: 12,
      prompt_tokens: 1_400_000,
      completion_tokens: 32_000,
      spend: 20.1,
    },
    { bucket: "2026-09-11T00:00:00Z", calls: 0, prompt_tokens: 0, completion_tokens: 0, spend: 0 },
    {
      bucket: "2026-09-12T00:00:00Z",
      calls: 20,
      prompt_tokens: 2_300_000,
      completion_tokens: 50_000,
      spend: 31.45,
    },
  ],
  wake_cadence_seconds: 1800,
};

export const mockAgentWake = {
  started_at: "2026-09-12T11:29:00Z",
  ended_at: "2026-09-12T11:29:42Z",
  trigger: "background",
  calls: 4,
  spend: 6.32,
  prompt_tokens: 468_000,
  completion_tokens: 3_100,
  min_prompt_tokens: 116_900,
  max_prompt_tokens: 117_100,
  models: ["litellm/openrouter/z-ai/glm-5.3"],
};

export const mockUserAgentWake = {
  ...mockAgentWake,
  started_at: "2026-09-12T09:02:00Z",
  ended_at: "2026-09-12T09:02:11Z",
  trigger: "user",
  calls: 2,
  spend: 0.42,
  min_prompt_tokens: 8_200,
  max_prompt_tokens: 8_200,
};

export const mockAgentActivityCall = {
  request_id: "gen-abc-123",
  occurred_at: "2026-09-12T11:29:00Z",
  model: "litellm/openrouter/z-ai/glm-5.3",
  status: "success",
  spend: 1.58,
  prompt_tokens: 117_000,
  completion_tokens: 780,
  request_duration_ms: 4120,
};

export const MOCK_RESTORE_POINT_ID = "55555555-5555-4555-8555-555555555555";
export const MOCK_PRE_RESTORE_POINT_ID = "66666666-6666-4666-8666-666666666666";

export const mockRestorePointManifest = {
  version: 2,
  agent_type: "openclaw",
  template_key: MOCK_TEMPLATE_KEY,
  template_version: 1,
  template_selection_type: "organization",
  override_version: null,
  model: "litellm/gpt-5-mini",
  effective_model: "litellm/gpt-5-mini",
  approval_mode: "auto",
  verbose_mode: false,
  skills: [],
};

export const mockRestorePoint = {
  id: MOCK_RESTORE_POINT_ID,
  agent_id: MOCK_AGENT_ID,
  label: "Before the rewrite",
  status: "READY",
  origin: "MANUAL",
  agent_type: "openclaw",
  archive_bytes: 2_097_152,
  file_count: 42,
  changed_file_count: 0,
  skipped_file_count: 0,
  failure_reason: null,
  reapply_configuration: false,
  configuration_error: null,
  config_manifest: mockRestorePointManifest,
  created_at: "2026-05-14T09:00:00Z",
  captured_at: "2026-05-14T09:01:00Z",
};

export const mockCapturingRestorePoint = {
  ...mockRestorePoint,
  status: "CAPTURING",
  archive_bytes: null,
  file_count: null,
  captured_at: null,
};

export const mockPreRestorePoint = {
  ...mockRestorePoint,
  id: MOCK_PRE_RESTORE_POINT_ID,
  label: "Automatic backup before restore",
  origin: "PRE_RESTORE",
};

export const mockPreStorageMovePoint = {
  ...mockRestorePoint,
  id: "88888888-8888-4888-8888-888888888888",
  label: "Automatic backup before storage change",
  origin: "PRE_STORAGE_MOVE",
};

export const MOCK_SCHEDULED_SNAPSHOT_ID = "77777777-7777-4777-8777-777777777777";

export const mockScheduledSnapshot = {
  ...mockRestorePoint,
  id: MOCK_SCHEDULED_SNAPSHOT_ID,
  label: "Scheduled snapshot",
  origin: "SCHEDULED",
  created_at: "2026-05-14T06:00:00Z",
  captured_at: "2026-05-14T06:01:00Z",
};

export function mockRestorePointsPage({
  items = [mockRestorePoint],
  cap = 5,
  manualCount,
  scheduledCap = 4,
  scheduleIntervalMinutes = 360,
}: {
  items?: unknown[];
  cap?: number;
  manualCount?: number;
  scheduledCap?: number;
  scheduleIntervalMinutes?: number;
} = {}) {
  return {
    page: 1,
    page_size: 20,
    total: items.length,
    items,
    cap,
    manual_count: manualCount ?? items.length,
    scheduled_cap: scheduledCap,
    schedule_interval_minutes: scheduleIntervalMinutes,
  };
}

// The classified failure the API returns for the quota exhaustion reported in
// AF staging: the same shape on the Agent read and as a failed start's error body.
export const mockProvisioningError = {
  code: "QUOTA_EXHAUSTED",
  category: "quota_exhausted",
  summary:
    "The agent could not start — its namespace has run out of resource quota. " +
    "Ask an administrator to free up or raise it, then start the agent again.",
  detail:
    "requests.storage: requested 1Gi, used 30Gi, limit 30Gi (quota example-quota, creating persistentvolumeclaims)",
};

// A failure whose code this build does not know, for the fallback copy path.
export const mockUnknownProvisioningError = {
  code: "PROVISIONING_FAILED",
  category: "unknown",
  summary:
    "The agent could not start — creating its runtime resources failed unexpectedly. " +
    "Try again; if it keeps failing, ask an administrator to check the cluster.",
  detail: null,
};

export const mockRbacProvisioningError = {
  code: "CLUSTER_PERMISSION_DENIED",
  category: "cluster_permission_denied",
  summary:
    "The agent could not start — Agent Barn's service account is missing RBAC permission to " +
    "create the agent's resources. Ask an administrator to review them.",
  detail: "cannot create deployments",
};

export const mockModelUnavailableError = {
  code: "MODEL_UNAVAILABLE",
  category: "model_unavailable",
  summary:
    "The agent couldn't run — its model was no longer available to this organization. " +
    "Choose another model or ask a Platform Administrator, then start the agent again.",
  detail: null,
};

export const mockAgentInError = {
  ...mockAgent,
  status: "ERROR",
  running_model: "",
  last_error: mockProvisioningError,
};
export const mockWebChatApprovalPrompt = {
  id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  direction: "OUTBOUND",
  content: "```\nrm -rf build\n```\nReply with one of: once, deny",
  occurred_at: "2026-09-01T08:00:00Z",
  delivery_status: "SUCCEEDED",
  cancel_requested_at: null,
  approval: {
    approval_id: "run_1:1726051234.5",
    command: "rm -rf build",
    choices: ["once", "deny"],
    choice_labels: { once: "Allow once", deny: "Deny" },
  },
};

export const mockSecret = {
  provider: "github",
  secret_name: "github-secret",
};

export const mockAssignedSkill = {
  id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
  name: "github",
  source: "aai_cli",
  required_providers: ["github"],
  tools_pointer: null,
  required: false,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

export const mockToolCall = {
  id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  agent_id: MOCK_AGENT_ID,
  session_id: "session-abc",
  tool_name: "read",
  arguments: { path: "/repo/config.yaml" },
  result: [{ type: "text", text: "db_host: postgres" }],
  status: "SUCCESS",
  occurred_at: "2026-05-21T10:00:00Z",
  completed_at: "2026-05-21T10:00:01Z",
  duration_ms: 1000,
};

export const mockAgentTemplate = {
  id: MOCK_TEMPLATE_ID,
  organization_id: MOCK_ORG_ID,
  template_key: MOCK_TEMPLATE_KEY,
  template_name: "Maya",
  template_source: "custom",
  version: 1,
  soul_md: "# Soul\nYou are a helpful assistant.",
  identity_md: "# Identity\nYou are an AI embedded in Slack.",
  user_md: "# Users\nTeam members.",
  tools_md: "# Tools\n- slack",
  agents_md: "",
  boot_md: "",
  bootstrap_md: "",
  heartbeat_md: "",
  required_skills: [],
  created_at: "2026-03-14T00:00:00Z",
  updated_at: "2026-05-14T09:14:00Z",
};

const mockOverrideSourceFields = {
  template_key: MOCK_TEMPLATE_KEY,
  template_name: "Maya",
  description: "Agent-specific configuration",
  soul_md: "# Soul\nYou are a helpful assistant.",
  identity_md: "# Identity\nYou are an AI embedded in Slack.",
  user_md: "# Users\nTeam members.",
  tools_md: "# Tools\n- slack",
  agents_md: "",
  boot_md: "",
  bootstrap_md: "",
  heartbeat_md: "",
  source_type: "organization",
  source_template_key: MOCK_TEMPLATE_KEY,
  source_template_version: 1,
  source_platform_template_id: null,
  source_agent_template_id: MOCK_TEMPLATE_ID,
  created_by_user_id: "88888888-8888-4888-8888-888888888888",
  author: {
    user_id: "88888888-8888-4888-8888-888888888888",
    email: "editor@example.com",
    full_name: "Ada Lovelace",
  },
  required_skills: [],
  created_at: "2026-05-14T09:14:00Z",
  updated_at: "2026-05-14T09:14:00Z",
};

export const mockAgentOverrideDraft = {
  id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  agent_id: MOCK_AGENT_ID,
  version: null,
  ...mockOverrideSourceFields,
  state: "draft",
  pin_type: "override",
};

export const mockAgentOverrideVersion = {
  id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  agent_id: MOCK_AGENT_ID,
  version: 1,
  ...mockOverrideSourceFields,
  state: "published",
  pin_type: "override",
};

export const mockAgentConfiguration = {
  agent_id: MOCK_AGENT_ID,
  active: {
    ...mockAgentTemplate,
    id: MOCK_TEMPLATE_ID,
    agent_id: MOCK_AGENT_ID,
    version: 1,
    description: null,
    source_type: "organization",
    source_template_key: MOCK_TEMPLATE_KEY,
    source_template_version: 1,
    source_platform_template_id: null,
    source_agent_template_id: MOCK_TEMPLATE_ID,
    created_by_user_id: null,
    author: null,
    state: "active",
    pin_type: "shared",
    template_source: "custom",
  },
  draft: null,
  shared_versions: [],
  override_versions: [],
};

export const mockTemplates = [
  {
    ...mockAgentTemplate,
    id: "55555555-5555-4555-8555-555555555551",
    organization_id: null,
    template_key: "general-purpose",
    template_name: "General Purpose",
    template_source: "pre-defined",
  },
  {
    ...mockAgentTemplate,
    id: "55555555-5555-4555-8555-555555555552",
    organization_id: null,
    template_key: "scrum-master",
    template_name: "Scrum Master",
    template_source: "pre-defined",
    soul_md: "# SOUL.md - Who {{ agent_display_name }} Is\nScrum master soul.",
  },
  {
    ...mockAgentTemplate,
    id: "55555555-5555-4555-8555-555555555553",
    template_key: "my-custom",
    template_name: "My Custom",
    template_source: "custom",
  },
];

// Two versions (latest first) for any lineage — used by version dropdowns.
export function mockVersionsForKey(templateKey: string) {
  const base = mockTemplates.find((t) => t.template_key === templateKey) ?? {
    ...mockAgentTemplate,
    template_key: templateKey,
    template_name: templateKey,
  };
  return [
    {
      ...base,
      id: "66666666-6666-4666-8666-666666666602",
      version: 2,
      soul_md: `# Soul v2\n${base.soul_md}`,
    },
    {
      ...base,
      id: "66666666-6666-4666-8666-666666666601",
      version: 1,
      soul_md: `# Soul v1\n${base.soul_md}`,
    },
  ];
}

export class AgentDataSupport {
  trackHiringRequests() {
    const creations: Record<string, unknown>[] = [];
    const starts: string[] = [];
    this.page.on("request", (request) => {
      if (request.method() !== "POST") return;
      const path = new URL(request.url()).pathname;
      if (/\/organizations\/[^/]+\/agents$/.test(path)) creations.push(request.postDataJSON());
      if (/\/organizations\/[^/]+\/agents\/[^/]+\/start$/.test(path)) starts.push(path);
    });
    return { creations, starts };
  }
  constructor(private page: Page) {}

  // Per-Agent health mocks, which also answer the list pages' batch request.
  private healthMocks = new Map<string, { status: number; body?: unknown }>();
  private batchHealthRouted = false;
  /** The Agent ids of each batch health request, in order. */
  readonly batchHealthRequests: string[][] = [];

  /** The main Web Chat thread reads as these messages; sending and the stream do nothing. */
  async interceptWebChatHistory(messages: Record<string, unknown>[]) {
    await this.page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route, request) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const path = new URL(request.url()).pathname;
      const history = path.endsWith("/messages") && request.method() === "GET";
      await route.fulfill({
        status: 200,
        contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
        body: path.endsWith("/stream") ? ": keep-alive\n\n" : JSON.stringify(history ? messages : []),
      });
    });
  }

  async interceptWebChatApprovalPrompt({
    answer,
    prompt = mockWebChatApprovalPrompt,
  }: {
    answer: (route: Route, request: Request) => Promise<void>;
    prompt?: typeof mockWebChatApprovalPrompt;
  }) {
    await this.page.route("**/api/v1/organizations/*/agents/*/web-chat/**", async (route, request) => {
      if (new URL(route.request().url()).pathname.endsWith("/details")) {
        await route.fallback();
        return;
      }
      const path = new URL(request.url()).pathname;
      if (path.endsWith("/messages") && request.method() === "POST") {
        await answer(route, request);
        return;
      }
      if (path.endsWith("/messages")) {
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([prompt]) });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: path.endsWith("/stream") ? "text/event-stream" : "application/json",
        body: path.endsWith("/stream") ? ": keep-alive\n\n" : "[]",
      });
    });
  }

  async interceptGetAgentsRequest({
    status = 200,
    detail = "Unable to load agents",
    body,
  }: {
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/agents**", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      // The full list and its summaries alike: a summary is the same Agent with fewer fields.
      if (!/\/api\/v1\/organizations\/[^/]+\/agents(\/summaries)?$/.test(url.pathname)) {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          status >= 400
            ? { detail }
            : (body ?? {
                page: 1,
                page_size: 50,
                total: 1,
                items: [mockAgent],
              }),
        ),
      });
    });
  }

  /** The Agent list answered page by page, as the API pages it, for a team too big for one page. */
  async interceptGetAgentsPagesRequest(items: unknown[]) {
    const requestedPages: number[] = [];
    await this.page.route("**/api/v1/organizations/*/agents/summaries?*", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const params = new URL(route.request().url()).searchParams;
      const page = Number(params.get("page") ?? 1);
      const pageSize = Number(params.get("page_size") ?? 50);
      requestedPages.push(page);
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          page,
          page_size: pageSize,
          total: items.length,
          items: items.slice((page - 1) * pageSize, page * pageSize),
        }),
      });
    });
    return requestedPages;
  }

  async interceptGetCustomApiConnectionsRequest(agentId = MOCK_AGENT_ID) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/custom-api-connections`, (route) =>
      route.request().method() === "GET" ? route.fulfill({ json: [] }) : route.fallback(),
    );
  }

  async interceptGetAgentRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to load agent",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.interceptGetCustomApiConnectionsRequest(agentId);
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? { ...mockAgent, id: agentId })),
      });
    });
  }

  /**
   * Answers one Organization's read of an Agent, ahead of `interceptGetAgentRequest`, which
   * answers every Organization's. Returns the requests it answered.
   */
  async interceptGetAgentRequestIn(
    organizationId: string,
    agentId: string,
    { status = 200, detail = "Unable to load agent", body }: { status?: number; detail?: string; body?: unknown } = {},
  ) {
    const requests: Request[] = [];
    await this.page.route(`**/api/v1/organizations/${organizationId}/agents/${agentId}`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      requests.push(route.request());
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          status >= 400 ? { detail } : (body ?? { ...mockAgent, id: agentId, organization_id: organizationId }),
        ),
      });
    });
    return requests;
  }

  async interceptGetAgentTemplateRequest({
    agentId = MOCK_AGENT_ID,
    version = 1,
    status = 200,
    detail = "Unable to load template",
    body,
  }: {
    agentId?: string;
    version?: number;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/template/${version}`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAgentTemplate)),
      });
    });
  }

  /** Serves the Agent's spend limit and captures what a PUT sent. The PUT answers
   *  with `saved`, or the GET body adjusted to the requested amount. */
  async interceptAgentLlmBudget({
    agentId = MOCK_AGENT_ID,
    budget,
    saveStatus = 200,
    saveDetail = "Unable to save the spend limit",
  }: {
    agentId?: string;
    budget?: Record<string, unknown>;
    saveStatus?: number;
    saveDetail?: string;
  } = {}) {
    const requests: unknown[] = [];
    let current: Record<string, unknown> = { ...mockAgentLlmBudget, ...(budget ?? {}) };
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/llm-budget`, async (route) => {
      const method = route.request().method();
      if (method === "PUT") {
        const body = route.request().postDataJSON() as { budget_usd: number | null };
        requests.push(body);
        if (saveStatus >= 400) {
          await route.fulfill({
            status: saveStatus,
            contentType: "application/json",
            body: JSON.stringify({ detail: saveDetail }),
          });
          return;
        }
        const own = body.budget_usd;
        current = {
          ...current,
          own_limit_usd: own,
          limit_usd: own ?? current.default_limit_usd,
          source: own == null ? "default" : "agent",
        };
      } else if (method !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(current) });
    });
    return requests;
  }

  async interceptAgentLlmBudgets({ rows }: { rows?: unknown[] } = {}) {
    await this.page.route("**/api/v1/organizations/*/agents/llm-budgets", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(rows ?? mockAgentLlmBudgetRows),
      });
    });
  }

  async interceptGetAgentConfigurationRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to load agent configuration",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/configuration`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAgentConfiguration)),
      });
    });
  }

  async interceptStartAgentOverrideDraftRequest({
    agentId = MOCK_AGENT_ID,
    status = 201,
    detail = "Unable to create override draft",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/configuration/draft`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAgentOverrideDraft)),
      });
    });
  }

  async interceptAgentDraftCheck(answer: () => unknown) {
    const check = `**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/configuration/draft/check`;
    await this.page.route(check, (route) => route.fulfill({ status: 200, json: answer() }));
    await this.page.route(`${check}/dismissals/*`, (route) => route.fulfill({ status: 204 }));
  }

  async interceptUpdateAgentOverrideDraftRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to update override draft",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/configuration/draft`, async (route) => {
      if (route.request().method() !== "PATCH") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAgentOverrideDraft)),
      });
    });
  }

  async interceptPublishAgentOverrideRequest({
    agentId = MOCK_AGENT_ID,
    status = 201,
    detail = "Unable to publish override",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/configuration/draft/publish`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAgentOverrideVersion)),
      });
    });
  }

  async interceptSelectAgentTemplateRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to select configuration",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/configuration/select`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          status >= 400 ? { detail } : (body ?? { ...mockAgent, template_pin_type: "override", override_version: 1 }),
        ),
      });
    });
  }

  async interceptGetAgentDiagnosticsRequest({ status = 200, body = {} }: { status?: number; body?: object } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}/diagnostics`, async (route) => {
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify({
          observed_at: "2026-09-17T12:30:00Z",
          available: true,
          pod_created_at: "2026-09-17T11:59:00Z",
          restart_count: 21,
          ready: false,
          waiting_reason: "CrashLoopBackOff",
          termination_reason: "Error",
          exit_code: 1,
          finished_at: "2026-09-17T12:28:00Z",
          current_logs: ["Starting gateway"],
          previous_logs: ["Legacy workspace setup state requires migration"],
          current_logs_available: true,
          previous_logs_available: true,
          ...body,
        }),
      });
    });
  }

  /** When idle autostop would stop the Agent; `stopsAfter` null means it won't. */
  async interceptGetAgentIdleAutostopRequest({
    agentId = MOCK_AGENT_ID,
    stopsAfter,
    idleDays = 7,
  }: {
    agentId?: string;
    stopsAfter: string | null;
    idleDays?: number;
  }) {
    const requests = { count: 0 };
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/idle-autostop`, async (route) => {
      requests.count += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          enabled: true,
          idle_days: idleDays,
          last_used_at: stopsAfter ? new Date(Date.parse(stopsAfter) - idleDays * 86_400_000).toISOString() : null,
          stops_after: stopsAfter,
        }),
      });
    });
    return requests;
  }

  async interceptGetAgentHealthRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    body,
  }: {
    agentId?: string;
    status?: number;
    body?: unknown;
  } = {}) {
    const requests = { count: 0 };
    this.healthMocks.set(agentId, { status, body });
    await this.routeBatchHealth();
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/healthz`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      requests.count += 1;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body ?? { status: "ok" }),
      });
    });
    return requests;
  }

  /** The Team and Usage pages ask for every Agent's health at once; answer from the
   *  per-Agent mocks, the way the API does (a pod that fails to answer reads error). */
  private async routeBatchHealth() {
    if (this.batchHealthRouted) return;
    this.batchHealthRouted = true;
    await this.page.route("**/api/v1/organizations/*/agents/health?*", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const agentIds = new URL(route.request().url()).searchParams.getAll("agent_ids");
      this.batchHealthRequests.push(agentIds);
      const items = agentIds.flatMap((agentId) => {
        const mock = this.healthMocks.get(agentId);
        if (!mock) return [];
        const health = mock.status === 200 ? (mock.body ?? { status: "ok" }) : { status: "error" };
        return [{ agent_id: agentId, ...(health as object) }];
      });
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(items) });
    });
  }

  async interceptGetConversationChannelsRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to load conversation channels",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/conversations/channels`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? [])),
      });
    });
  }

  async interceptGetModelsRequest({
    status = 200,
    detail = "Unable to load models",
    body,
  }: {
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/agents/models**", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? [])),
      });
    });
  }

  async interceptGetShareRolesRequest({
    status = 200,
    detail = "Unable to load share roles",
    body,
  }: {
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/agents/share-roles", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAccessRoles)),
      });
    });
  }

  async interceptGetAgentShareRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to load sharing settings",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/share`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockShareSettingsRestricted)),
      });
    });
  }

  async interceptPutAgentShareRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to save sharing settings",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/share`, async (route) => {
      if (route.request().method() !== "PUT") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockShareSettingsRestricted)),
      });
    });
  }

  async interceptNameSuggestionRequest({
    firstName = "Brandon",
    status = 200,
  }: { firstName?: string; status?: number } = {}) {
    await this.page.route("**/api/v1/organizations/*/agents/name-suggestion", async (route) => {
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status === 200 ? { first_name: firstName } : { detail: "Suggestion unavailable" }),
      });
    });
  }

  async interceptCreateAgentRequest({
    status = 201,
    detail = "Unable to create agent",
    body,
  }: {
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/agents", async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAgent)),
      });
    });
  }

  async interceptDeleteAgentRequest({
    agentId = MOCK_AGENT_ID,
    status = 204,
    detail = "Unable to delete agent",
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}`, async (route) => {
      if (route.request().method() !== "DELETE") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: status >= 400 ? JSON.stringify({ detail }) : "",
      });
    });
  }

  /**
   * `detail` is fulfilled verbatim, so a test can send either a plain string or
   * the structured provisioning failure a failed start really returns.
   */
  async interceptStartAgentRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to start agent",
    body,
    networkError = false,
  }: {
    agentId?: string;
    status?: number;
    detail?: unknown;
    body?: unknown;
    networkError?: boolean;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/start`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      if (networkError) {
        await route.abort("failed");
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? { ...mockAgent, id: agentId, status: "RUNNING" })),
      });
    });
  }

  async interceptStopAgentRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to stop agent",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/stop`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? { ...mockAgent, id: agentId, status: "STOPPED" })),
      });
    });
  }

  async interceptPairAgentRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to pair agent",
    message = "Agent paired successfully",
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    message?: string;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/pair`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : { message }),
      });
    });
  }

  async interceptApplyIntegrationsRequest({
    status = 200,
    detail = "Could not apply integrations",
    body = mockAgent,
  }: {
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    const requests: Record<string, unknown>[] = [];
    await this.page.route(`**/api/v1/organizations/*/agents/${MOCK_AGENT_ID}`, async (route) => {
      if (route.request().method() !== "PATCH") return route.fallback();
      requests.push(route.request().postDataJSON());
      await route.fulfill({ status, json: status >= 400 ? { detail } : body });
    });
    return requests;
  }

  async interceptUpdateAgentRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to update agent",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}`, async (route) => {
      if (route.request().method() !== "PATCH") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? { ...mockAgent, id: agentId })),
      });
    });
  }

  async interceptSlackChannelsRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    body,
  }: {
    agentId?: string;
    status?: number;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/slack/channels*`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          body ?? [
            { id: "C001", name: "general" },
            { id: "C002", name: "engineering" },
          ],
        ),
      });
    });
  }

  async interceptSlackUsersRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    body,
  }: {
    agentId?: string;
    status?: number;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/slack/users*`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          body ?? [
            { id: "U001", name: "alice", real_name: "Alice Smith" },
            { id: "U002", name: "bob", real_name: "Bob Jones" },
          ],
        ),
      });
    });
  }

  async interceptGetTemplatesRequest({
    status = 200,
    detail = "Unable to load templates",
    body,
    catalog,
  }: {
    status?: number;
    detail?: string;
    body?: unknown;
    catalog?: { template_key: string; template_name: string; template_source: string }[];
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/templates*", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      if (!/\/api\/v1\/organizations\/[^/]+\/templates$/.test(url.pathname)) {
        await route.fallback();
        return;
      }
      // Apply search/source params so specs can assert filtering behavior.
      const search = url.searchParams.get("search")?.toLowerCase();
      const source = url.searchParams.get("source");
      let items = catalog ?? mockTemplates;
      if (search) {
        items = items.filter(
          (t) => t.template_name.toLowerCase().includes(search) || t.template_key.toLowerCase().includes(search),
        );
      }
      if (source) {
        items = items.filter((t) => t.template_source === source);
      }
      const page = Number(url.searchParams.get("page") ?? 1);
      const pageSize = Number(url.searchParams.get("page_size") ?? 50);
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          status >= 400
            ? { detail }
            : (body ?? {
                page,
                page_size: pageSize,
                total: items.length,
                items: items.slice((page - 1) * pageSize, page * pageSize),
              }),
        ),
      });
    });
  }

  async interceptGetTemplateRequest({
    templateKey = MOCK_TEMPLATE_KEY,
    status = 200,
    detail = "Unable to load template",
    body,
  }: {
    templateKey?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/templates/${templateKey}`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const fallback = mockTemplates.find((t) => t.template_key === templateKey) ?? mockAgentTemplate;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? fallback)),
      });
    });
  }

  async interceptGetTemplateVersionsRequest({
    status = 200,
    detail = "Unable to load versions",
    body,
  }: {
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/templates/*/versions", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const match = new URL(route.request().url()).pathname.match(/\/templates\/([^/]+)\/versions$/);
      const templateKey = match ? match[1] : MOCK_TEMPLATE_KEY;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockVersionsForKey(templateKey))),
      });
    });
  }

  async interceptCreateTemplateRequest({
    status = 201,
    detail = "Unable to create template",
    body,
  }: {
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route("**/api/v1/organizations/*/templates", async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAgentTemplate)),
      });
    });
  }

  async interceptUpdateTemplateRequest({
    templateKey = MOCK_TEMPLATE_KEY,
    status = 200,
    detail = "Unable to update template",
    body,
  }: {
    templateKey?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/templates/${templateKey}`, async (route) => {
      if (route.request().method() !== "PATCH") {
        await route.fallback();
        return;
      }
      const fallback = mockTemplates.find((t) => t.template_key === templateKey) ?? mockAgentTemplate;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? { ...fallback, version: fallback.version + 1 })),
      });
    });
  }

  async interceptUpdateTemplateFromPlatformRequest({
    templateKey = MOCK_TEMPLATE_KEY,
    status = 201,
    detail = "Unable to apply platform template update",
    body,
  }: {
    templateKey?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/templates/${templateKey}/platform-update`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      const fallback = mockTemplates.find((t) => t.template_key === templateKey) ?? mockAgentTemplate;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(
          status >= 400
            ? { detail }
            : (body ?? { ...fallback, version: fallback.version + 1, platform_update_available: false }),
        ),
      });
    });
  }

  async interceptGetToolCallsRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to load tool calls",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/tool-calls*`, async (route) => {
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
            : (body ?? {
                page: 1,
                page_size: 20,
                total: 1,
                items: [mockToolCall],
              }),
        ),
      });
    });
  }

  async interceptValidateIntegrationRequest({
    agentId = MOCK_AGENT_ID,
    provider = "github",
    status = 404,
    detail = "Agent not found",
    body,
  }: {
    agentId?: string;
    provider?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(
      `**/api/v1/organizations/*/agents/${agentId}/integrations/${provider}/validate`,
      async (route) => {
        if (route.request().method() !== "POST") {
          await route.fallback();
          return;
        }
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify(status >= 400 ? { detail } : body),
        });
      },
    );
  }

  /**
   * Restore point list. `body` may be a function, resolved per request, so a test
   * can move a capture along between reads — which is how the real thing behaves,
   * since the API resolves a row only when someone reads it.
   */
  async interceptGetRestorePointsRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to load restore points",
    body,
    secondPageBody,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown | (() => unknown);
    secondPageBody?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/restore-points*`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const requestedPage = Number(new URL(route.request().url()).searchParams.get("page") ?? 1);
      const firstPage = typeof body === "function" ? (body as () => unknown)() : (body ?? mockRestorePointsPage());
      const payload = requestedPage > 1 && secondPageBody ? secondPageBody : firstPage;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : payload),
      });
    });
  }

  async interceptCreateRestorePointRequest({
    agentId = MOCK_AGENT_ID,
    status = 202,
    detail = "Unable to capture a restore point",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/restore-points`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockCapturingRestorePoint)),
      });
    });
  }

  async interceptRestoreRestorePointRequest({
    agentId = MOCK_AGENT_ID,
    restorePointId = MOCK_RESTORE_POINT_ID,
    status = 202,
    detail = "Unable to restore",
    body,
  }: {
    agentId?: string;
    restorePointId?: string;
    status?: number;
    detail?: unknown;
    body?: unknown;
  } = {}) {
    await this.page.route(
      `**/api/v1/organizations/*/agents/${agentId}/restore-points/${restorePointId}/restore`,
      async (route) => {
        if (route.request().method() !== "POST") {
          await route.fallback();
          return;
        }
        await route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify(status >= 400 ? { detail } : (body ?? { ...mockRestorePoint, status: "RESTORING" })),
        });
      },
    );
  }

  async interceptDeleteRestorePointRequest({
    agentId = MOCK_AGENT_ID,
    restorePointId = MOCK_RESTORE_POINT_ID,
    status = 204,
    detail = "Unable to delete",
  }: {
    agentId?: string;
    restorePointId?: string;
    status?: number;
    detail?: string;
  } = {}) {
    await this.page.route(
      `**/api/v1/organizations/*/agents/${agentId}/restore-points/${restorePointId}`,
      async (route) => {
        if (route.request().method() !== "DELETE") {
          await route.fallback();
          return;
        }
        await route.fulfill({
          status,
          contentType: status >= 400 ? "application/json" : "text/plain",
          body: status >= 400 ? JSON.stringify({ detail }) : "",
        });
      },
    );
  }

  // Matched by RegExp rather than glob: the summary route differs from its two
  // children only by what follows "activity", and a glob cannot say "or nothing".
  async interceptGetAgentActivityRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    detail = "Unable to load activity",
    body,
  }: {
    agentId?: string;
    status?: number;
    detail?: string;
    body?: unknown;
  } = {}) {
    await this.page.route(new RegExp(`/agents/${agentId}/activity(\\?|$)`), async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(status >= 400 ? { detail } : (body ?? mockAgentActivitySummary)),
      });
    });
  }

  async interceptGetAgentWakesRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    items = [mockAgentWake],
    onRequest,
  }: {
    agentId?: string;
    status?: number;
    items?: unknown[];
    onRequest?: (url: URL) => void;
  } = {}) {
    await this.page.route(new RegExp(`/agents/${agentId}/activity/wakes`), async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      onRequest?.(url);
      const trigger = url.searchParams.get("trigger");
      const matching = trigger ? items.filter((item) => (item as { trigger: string }).trigger === trigger) : items;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify({ page: 1, page_size: 25, total: matching.length, items: matching }),
      });
    });
  }

  async interceptGetAgentActivityCallsRequest({
    agentId = MOCK_AGENT_ID,
    status = 200,
    items = [mockAgentActivityCall],
    onRequest,
  }: {
    agentId?: string;
    status?: number;
    items?: unknown[];
    onRequest?: (url: URL) => void;
  } = {}) {
    await this.page.route(new RegExp(`/agents/${agentId}/activity/calls`), async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      onRequest?.(new URL(route.request().url()));
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify({ page: 1, page_size: 50, total: items.length, items }),
      });
    });
  }
}
