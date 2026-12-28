import type { Page, Route } from "@playwright/test";

const GIB = 1024 ** 3;

export const STANDARD_STORAGE_SIZE_ID = "00000000-0000-7000-8000-00000000d15c";

type StorageSize = {
  id: string;
  name: string;
  storage_bytes: number;
  enabled: boolean;
  is_default: boolean;
  sort_order: number;
  created_at: string;
  updated_at: string;
  agent_count: number;
  following_agent_count: number;
};

export function mockStorageSize(overrides: Partial<StorageSize> = {}): StorageSize {
  return {
    id: STANDARD_STORAGE_SIZE_ID,
    name: "Standard",
    storage_bytes: 1 * GIB,
    enabled: true,
    is_default: true,
    sort_order: 0,
    created_at: "2026-11-29T09:00:00Z",
    updated_at: "2026-11-29T09:00:00Z",
    agent_count: 0,
    following_agent_count: 0,
    ...overrides,
  };
}

function option({ id, name, storage_bytes, is_default }: StorageSize) {
  return { id, name, storage_bytes, is_default };
}

const reply = (route: Route, status: number, body?: unknown) =>
  route.fulfill({ status, contentType: "application/json", body: body === undefined ? "" : JSON.stringify(body) });

/**
 * The Agent Storage Size catalog, kept in memory the way the API keeps it: one default, made by
 * switching, never by clearing. Returns what each write sent.
 */
export class AgentStorageSizeDataSupport {
  constructor(private page: Page) {}

  async intercept({
    sizes = [mockStorageSize()],
    failWith,
    sizesEnforced = true,
    failToLoad = false,
  }: {
    sizes?: StorageSize[];
    failWith?: { status: number; detail: string };
    sizesEnforced?: boolean;
    failToLoad?: boolean;
  } = {}) {
    const catalog = sizes.map((size) => ({ ...size }));
    const writes: { method: string; id?: string; body?: Record<string, unknown> }[] = [];
    let created = 0;

    await this.page.route(
      (url) => url.pathname.endsWith("/api/v1/platform/agent-storage-sizes"),
      async (route) => {
        const method = route.request().method();
        if (method === "GET")
          return failToLoad ? reply(route, 500, { detail: "Internal Server Error" }) : reply(route, 200, catalog);
        const body = route.request().postDataJSON() as Record<string, unknown>;
        writes.push({ method, body });
        if (failWith) return reply(route, failWith.status, { detail: failWith.detail });
        created += 1;
        const size = mockStorageSize({
          ...(body as Partial<StorageSize>),
          id: `33333333-3333-4333-8333-${String(created).padStart(12, "0")}`,
          is_default: false,
        });
        catalog.push(size);
        return reply(route, 201, size);
      },
    );

    await this.page.route("**/api/v1/platform/agent-storage-sizes/*", async (route) => {
      const method = route.request().method();
      const id = route.request().url().split("/").pop() ?? "";
      if (id === "enforcement") return reply(route, 200, { sizes_enforced: sizesEnforced });
      const size = catalog.find((candidate) => candidate.id === id);
      const body = method === "PATCH" ? (route.request().postDataJSON() as Record<string, unknown>) : undefined;
      writes.push({ method, id, body });
      if (failWith) return reply(route, failWith.status, { detail: failWith.detail });
      if (!size) return reply(route, 404, { detail: "Storage size not found" });
      if (method === "DELETE") {
        catalog.splice(catalog.indexOf(size), 1);
        return reply(route, 204);
      }
      if (body?.is_default) catalog.forEach((candidate) => (candidate.is_default = false));
      Object.assign(size, body);
      return reply(route, 200, size);
    });

    return { writes, catalog };
  }

  /** What the active Organization may choose: the default first, then `allowed`. */
  async interceptOrganizationStorageSizes({
    allowed = [],
    defaultSize = mockStorageSize(),
    sizesEnforced = true,
  }: { allowed?: StorageSize[]; defaultSize?: StorageSize; sizesEnforced?: boolean } = {}) {
    await this.page.route("**/api/v1/organizations/*/agent-storage-sizes", (route) =>
      reply(route, 200, {
        can_choose: allowed.length > 0,
        sizes: [defaultSize, ...allowed].map(option),
        sizes_enforced: sizesEnforced,
      }),
    );
  }

  /** The platform setting an Organization's allowed set; answers with the Organization as saved. */
  async interceptSetOrganizationStorageSizes(organization: Record<string, unknown>) {
    const writes: { agent_storage_size_ids: string[] }[] = [];
    await this.page.route(`**/api/v1/platform/organizations/${organization.id}/agent-storage-sizes`, async (route) => {
      const body = route.request().postDataJSON() as { agent_storage_size_ids: string[] };
      writes.push(body);
      Object.assign(organization, { agent_storage_size_ids: body.agent_storage_size_ids });
      await reply(route, 200, organization);
    });
    return { writes };
  }

  /** Choosing an Agent's storage size: answers with the Agent on it. */
  /**
   * Choosing an Agent's storage size, answered as the API does: a size it has room for changes at
   * once; a smaller one than `provisioned_storage_bytes` is refused with STORAGE_MOVE_REQUIRED
   * (carrying `contentBytes`, measured two days ago, and the API's limit for the size, about 82%
   * of it) unless `move_data` confirms it, which starts a move (202).
   */
  async interceptSetAgentStorageSize(
    agent: Record<string, unknown>,
    sizes: StorageSize[],
    { contentBytes = null }: { contentBytes?: number | null } = {},
  ) {
    const writes: { agent_storage_size_id: string | null; move_data?: boolean }[] = [];
    await this.page.route(`**/api/v1/organizations/*/agents/${agent.id}/agent-storage-size`, async (route) => {
      const body = route.request().postDataJSON() as { agent_storage_size_id: string | null; move_data?: boolean };
      writes.push(body);
      const size =
        sizes.find((candidate) => candidate.id === body.agent_storage_size_id) ?? sizes.find((s) => s.is_default);
      const has = agent.provisioned_storage_bytes as number | null | undefined;
      if (size && has != null && size.storage_bytes < has) {
        if (!body.move_data) {
          await reply(route, 409, {
            detail: {
              code: "STORAGE_MOVE_REQUIRED",
              message: "A smaller size moves this agent's files to new storage. The agent is stopped while they move.",
              provisioned_storage_bytes: has,
              content_bytes: contentBytes,
              content_measured_at:
                contentBytes === null ? null : new Date(Date.now() - 2 * 24 * 60 * 60 * 1000).toISOString(),
              fit_limit_bytes: Math.floor(size.storage_bytes * 0.82),
            },
          });
          return;
        }
        await reply(route, 202, {
          ...agent,
          status: "STOPPED",
          storage_move: {
            in_progress: true,
            interrupted: false,
            step: "CAPTURING",
            outcome: null,
            target_storage_size: option(size),
            restore_point_id: null,
            failure_reason: null,
          },
        });
        return;
      }
      await reply(route, 200, {
        ...agent,
        agent_storage_size_id: body.agent_storage_size_id,
        agent_storage_size: size ? option(size) : null,
      });
    });
    return { writes };
  }

  /** Finishing an interrupted move: answers with the Agent's move running again. */
  async interceptFinishStorageMove(agent: Record<string, unknown> & { storage_move?: Record<string, unknown> }) {
    const finishes: string[] = [];
    await this.page.route(`**/api/v1/organizations/*/agents/${agent.id}/storage-move/finish`, async (route) => {
      finishes.push(route.request().method());
      await reply(route, 202, {
        ...agent,
        storage_move: { ...agent.storage_move, in_progress: true, interrupted: false },
      });
    });
    return { finishes };
  }
}
