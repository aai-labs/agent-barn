import type { Page, Route } from "@playwright/test";

import { TEST_ORG_ID } from "../../constants";
import { MOCK_AGENT_ID } from "./agent-data-support.po";

type Json = Record<string, unknown>;
type RecordedRequest = { method: string; url: URL; body: unknown };

export function mockAnomaly(overrides: Json = {}): Json {
  return {
    id: `aaaaaaaa-0000-4000-8000-${String(Math.floor(Math.random() * 1e12)).padStart(12, "0")}`,
    signal: "TOOL_CALLS_PER_HOUR",
    subject: null,
    observed_value: 400,
    usual_value: 100,
    threshold: 152,
    started_at: "2026-11-16T09:15:00Z",
    last_observed_at: "2026-11-16T10:28:00Z",
    ended_at: null,
    classification_state: "STATISTICS_ONLY",
    classification: null,
    acknowledgement: null,
    resolution: null,
    ...overrides,
  };
}

export function mockNormalBehaviour(overrides: Json = {}): Json {
  return {
    detection_enabled: true,
    enough_history: true,
    active_days: 9,
    rates: [
      { signal: "TOOL_CALLS_PER_HOUR", usual: 100, threshold: 152, active_hours: 61 },
      { signal: "LLM_TOKENS_PER_HOUR", usual: 42_000, threshold: 87_000, active_hours: 61 },
    ],
    tools: ["exec", "web_fetch"],
    integrations: ["crm"],
    integration_actions: ["crm read"],
    destinations: ["docs.example.com"],
    override: { sensitivity: "NORMAL", max_llm_tokens_per_hour: null, max_llm_calls_per_hour: null },
    can_manage: true,
    ...overrides,
  };
}

/** A review the mock API records: the item's acknowledgement or resolution, by "Test User". */
function review(anomalies: Json[], url: URL, body: Json): Json {
  const [, id, action] = url.pathname.match(/anomalies\/([^/]+)\/(acknowledge|resolve)$/) ?? [];
  const index = anomalies.findIndex((anomaly) => anomaly.id === id);
  const decided = { by: "Test User", at: "2026-11-27T10:00:00Z", note: body.note ?? null };
  const updated =
    action === "resolve"
      ? { ...anomalies[index], resolution: { ...decided, outcome: body.outcome } }
      : { ...anomalies[index], acknowledgement: decided };
  anomalies[index] = updated;
  return updated;
}

/** Where an item stands with reviewers, as the API derives it. */
function reviewStatus(anomaly: Json): string {
  if (anomaly.resolution) return "RESOLVED";
  return anomaly.acknowledgement ? "ACKNOWLEDGED" : "NEW";
}

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

export interface AnomalyMock {
  requests: RecordedRequest[];
}

export class AnomalyDataSupport {
  constructor(private page: Page) {}

  /** The Organization's own setting and alerts: reads return the current values, writes
   * store whichever they give. `platformEnabled: false` answers as the API does while the
   * checks are off for the platform: the read says so, and a write is not found. */
  async interceptDetection({
    enabled = true,
    alertsEnabled = true,
    canManage = true,
    tierAllows = true,
    platformEnabled = true,
    organizationId = TEST_ORG_ID,
  }: {
    enabled?: boolean;
    alertsEnabled?: boolean;
    canManage?: boolean;
    tierAllows?: boolean;
    platformEnabled?: boolean;
    organizationId?: string;
  } = {}): Promise<AnomalyMock> {
    const mock: AnomalyMock = { requests: [] };
    let current = { enabled, alerts_enabled: alertsEnabled };
    await this.page.route(`**/api/v1/organizations/${organizationId}/anomaly-detection`, async (route) => {
      const request = route.request();
      const body = request.postDataJSON?.() ?? null;
      mock.requests.push({ method: request.method(), url: new URL(request.url()), body });
      if (request.method() === "PUT") {
        if (!platformEnabled) return json(route, 404, { detail: "Not found." });
        current = { ...current, ...(body as Json) };
      }
      return json(route, 200, {
        ...current,
        platform_enabled: platformEnabled,
        tier_allows: tierAllows,
        can_manage: canManage,
        updated_at: null,
      });
    });
    return mock;
  }

  /** The platform-wide switch: reads return the current value, writes store theirs. */
  async interceptPlatformSettings({ enabled = false }: { enabled?: boolean } = {}): Promise<AnomalyMock> {
    const mock: AnomalyMock = { requests: [] };
    let current = enabled;
    await this.page.route("**/api/v1/platform/settings/anomaly-detection", async (route) => {
      const request = route.request();
      const body = request.postDataJSON?.() ?? null;
      mock.requests.push({ method: request.method(), url: new URL(request.url()), body });
      if (request.method() === "PUT") current = (body as { enabled: boolean }).enabled;
      return json(route, 200, { enabled: current, updated_at: current ? "2026-12-03T09:00:00Z" : null });
    });
    return mock;
  }

  /** One Agent's Anomalies, its learned normal, and override writes. */
  async interceptAgent({
    anomalies = [],
    normal = mockNormalBehaviour(),
    agentId = MOCK_AGENT_ID,
    organizationId = TEST_ORG_ID,
    refuseRelease,
    activityDetails = {},
  }: {
    anomalies?: Json[];
    normal?: Json;
    agentId?: string;
    organizationId?: string;
    /** Answer a release with this 409 reason instead of releasing. */
    refuseRelease?: string;
    /** A flagged item's full tool call or message, by the item's id. */
    activityDetails?: Record<string, Json>;
  } = {}): Promise<AnomalyMock> {
    const mock: AnomalyMock = { requests: [] };
    const base = `**/api/v1/organizations/${organizationId}/agents/${agentId}`;
    await this.page.route(`${base}/quarantine/release`, async (route) => {
      mock.requests.push({ method: "POST", url: new URL(route.request().url()), body: null });
      if (refuseRelease) return json(route, 409, { detail: refuseRelease });
      return route.fulfill({ status: 204 });
    });
    let current = normal;
    await this.page.route(`${base}/anomalies**`, async (route) => {
      const url = new URL(route.request().url());
      if (route.request().method() === "POST") {
        const body = (route.request().postDataJSON() ?? {}) as Json;
        mock.requests.push({ method: "POST", url, body });
        return json(route, 200, review(anomalies, url, body));
      }
      mock.requests.push({ method: route.request().method(), url, body: null });
      const detail = url.pathname.match(/\/anomalies\/([^/]+)\/activity$/);
      if (detail) {
        const found = activityDetails[detail[1]];
        return found ? json(route, 200, found) : json(route, 404, { detail: "Flagged activity not found." });
      }
      const page = Number(url.searchParams.get("page") ?? 1);
      const pageSize = Number(url.searchParams.get("page_size") ?? 50);
      const statuses = url.searchParams.getAll("status");
      const listed = statuses.length
        ? anomalies.filter((anomaly) => statuses.includes(reviewStatus(anomaly)))
        : anomalies;
      const items = listed.slice((page - 1) * pageSize, page * pageSize);
      return json(route, 200, { page, page_size: pageSize, total: listed.length, items });
    });
    await this.page.route(`${base}/normal-behaviour`, async (route) => {
      mock.requests.push({ method: "GET", url: new URL(route.request().url()), body: null });
      return json(route, 200, current);
    });
    await this.page.route(`${base}/anomaly-override`, async (route) => {
      const body = route.request().postDataJSON();
      mock.requests.push({ method: "PUT", url: new URL(route.request().url()), body });
      current = { ...current, override: body };
      return json(route, 200, body);
    });
    return mock;
  }

  /** The Organization's list of every Agent's flagged items, and reviews made from it. */
  async interceptOrganization({
    anomalies = [],
    organizationId = TEST_ORG_ID,
  }: { anomalies?: Json[]; organizationId?: string } = {}): Promise<AnomalyMock> {
    const mock: AnomalyMock = { requests: [] };
    const listPath = `/api/v1/organizations/${organizationId}/anomalies`;
    await this.page.route(
      (url) => url.pathname === listPath,
      async (route) => {
        const url = new URL(route.request().url());
        mock.requests.push({ method: "GET", url, body: null });
        const page = Number(url.searchParams.get("page") ?? 1);
        const pageSize = Number(url.searchParams.get("page_size") ?? 50);
        const items = anomalies.slice((page - 1) * pageSize, page * pageSize);
        return json(route, 200, { page, page_size: pageSize, total: anomalies.length, items });
      },
    );
    await this.page.route(/\/agents\/[^/]+\/anomalies\/[^/]+\/(acknowledge|resolve)$/, async (route) => {
      const url = new URL(route.request().url());
      const body = (route.request().postDataJSON() ?? {}) as Json;
      mock.requests.push({ method: "POST", url, body });
      return json(route, 200, review(anomalies, url, body));
    });
    return mock;
  }
}
