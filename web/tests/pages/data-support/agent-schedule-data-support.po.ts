import { Page } from "@playwright/test";

export type MockSchedule = Record<string, unknown> & { id: string; agent_id: string; name: string };

export const mockSchedule = (overrides: Partial<MockSchedule> & { agent_id: string }): MockSchedule => ({
  id: "job-1",
  agent_name: "Sprint Helper",
  name: "blocker-scan",
  schedule: "0 9 * * *",
  state: "active",
  managed: false,
  last_run_at: new Date(Date.now() - 2 * 3_600_000).toISOString(),
  last_status: "ok",
  next_run_at: new Date(Date.now() + 20 * 3_600_000).toISOString(),
  last_output: "Two blockers: PROJ-1 waits on review.",
  last_output_at: new Date(Date.now() - 26 * 3_600_000).toISOString(),
  prompt: "List the sprint's blocked tickets.",
  skills: null,
  tools: null,
  needs_approvals_off: false,
  recent_runs: 7,
  failed_runs: 0,
  silent_runs: 1,
  background_wakes: 7,
  background_spend: 0.42,
  noisy: false,
  can_manage: true,
  ...overrides,
});

// An OpenClaw Agent's tools; a plugin's tools come without a group.
export const MOCK_TOOLS = [
  { name: "web_search", description: "Search the web", group: "Web" },
  { name: "web_fetch", description: "Fetch web content", group: "Web" },
  { name: "memory_search", description: "Search memory", group: "Memory" },
  { name: "agentbarn_task", description: "Create and update tasks", group: "" },
  { name: "agentbarn_workflow", description: "Manage workflows", group: "" },
  { name: "firecrawl_scrape", description: "Scrape a page", group: "" },
];

export class AgentScheduleDataSupport {
  constructor(private page: Page) {}

  /** Stateful mock of an Agent's schedules: pausing, resuming and removing change what is
   * listed next, and every change is recorded as `<action> <agent id>/<schedule id>`. */
  async interceptScheduleRequests({
    agentId,
    schedules,
    sources,
    refuseEdits,
    skills = [],
    tools = MOCK_TOOLS,
  }: {
    agentId: string;
    schedules: MockSchedule[];
    /** The skills a job can attach, as the Agent lists them. */
    skills?: Record<string, string>[];
    /** The tools a job can be limited to, as the Agent lists them. */
    tools?: Record<string, string>[];
    sources?: Record<string, unknown>[];
    /** Answer every edit with this error detail instead of applying it. */
    refuseEdits?: string;
  }) {
    const current = schedules.map((schedule) => ({ ...schedule }));
    const changes: string[] = [];
    const listed = sources ?? [
      { agent_id: agentId, agent_name: "Sprint Helper", captured_at: new Date().toISOString(), stale: false },
    ];

    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/schedules`, (route) =>
      route.fulfill({ json: { schedules: current, sources: listed } }),
    );
    await this.page.route(
      /\/api\/v1\/organizations\/[^/]+\/agents\/([^/]+)\/schedules\/([^/]+)(?:\/(pause|resume))?$/,
      async (route) => {
        const match = new URL(route.request().url()).pathname.match(
          /agents\/([^/]+)\/schedules\/([^/]+)(?:\/(pause|resume))?$/,
        );
        const [, owner, scheduleId, action] = match ?? [];
        const method = route.request().method();
        const index = current.findIndex((schedule) => schedule.id === scheduleId && schedule.agent_id === owner);
        if (method === "PATCH") {
          const body = route.request().postDataJSON() as Record<string, string>;
          changes.push(`edit ${owner}/${scheduleId} ${JSON.stringify(body)}`);
          if (refuseEdits) {
            await route.fulfill({ status: 400, json: { detail: refuseEdits } });
            return;
          }
          // OpenClaw lists a zoned cron with its zone after it.
          const { timezone, tools: limit, ...fields } = body as Record<string, unknown>;
          if (timezone) fields.schedule = `${fields.schedule} (${timezone})`;
          if (limit !== undefined) fields.tools = limit === "all" ? null : limit;
          current[index] = { ...current[index], ...fields };
          await route.fulfill({ status: 204, body: "" });
          return;
        }
        const verb = method === "DELETE" ? "remove" : action;
        changes.push(`${verb} ${owner}/${scheduleId}`);
        if (verb === "remove") current.splice(index, 1);
        else current[index] = { ...current[index], state: verb === "pause" ? "paused" : "active" };
        await route.fulfill({ status: 204, body: "" });
      },
    );
    // Registered last so it wins over the schedule-id route above.
    await this.page.route(`**/api/v1/organizations/*/agents/*/schedules/skills`, (route) =>
      route.fulfill({ json: { skills } }),
    );
    await this.page.route(`**/api/v1/organizations/*/agents/*/schedules/tools`, (route) =>
      route.fulfill({ json: { tools } }),
    );
    return { changes };
  }
}
