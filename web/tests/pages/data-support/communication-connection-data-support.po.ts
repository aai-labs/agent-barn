import { Page } from "@playwright/test";

import {
  COMMUNICATION_CONNECTION_ID,
  mockCommunicationConnection,
  mockCommunicationConnectionJournalPage,
  mockCommunicationConnectionSummary,
  mockCommunicationDeliveryJournalPage,
  mockCommunicationDeliveryLifecyclePage,
  mockCommunicationDeliveryLifecyclePage2,
  mockCommunicationPlatforms,
  mockCreatedCommunicationConnection,
  mockUpdatedCommunicationConnection,
} from "../../fixtures/communication-connections";

export class CommunicationConnectionDataSupport {
  constructor(private page: Page) {}

  async interceptQuickStartConnections(agentId: string, connectionId: string, { loseFirstResponse = false } = {}) {
    const connection = {
      ...mockCommunicationConnection,
      id: connectionId,
      agent_id: agentId,
      platform_key: "agentbarn_telegram",
      display_name: "Telegram",
      external_identity: "@AgentBarnTestBot",
      settings: {},
    };
    let saved = false;
    const creates: unknown[] = [];
    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/connections`, async (route) => {
      if (route.request().method() === "GET") return route.fulfill({ json: saved ? [connection] : [] });
      if (route.request().method() !== "POST") return route.fallback();
      creates.push(route.request().postDataJSON());
      saved = true;
      if (loseFirstResponse && creates.length === 1) return route.abort("failed");
      return route.fulfill({ status: 201, json: connection });
    });
    return creates;
  }

  async interceptChannelsRequests({
    agentId,
    connection,
    deliveryJournal = mockCommunicationDeliveryJournalPage,
  }: {
    agentId: string;
    connection?: Partial<typeof mockCommunicationConnection>;
    deliveryJournal?: typeof mockCommunicationDeliveryJournalPage;
  }) {
    const savedConnection = { ...mockCommunicationConnection, ...connection };
    await this.page.route("**/api/v1/organizations/*/communication-platforms", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(mockCommunicationPlatforms),
      });
    });

    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/connection-directory-preview`, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      const kind = route.request().postDataJSON()?.kind as string | undefined;
      const entriesByKind: Record<string, { id: string; label: string; detail: string | null }[]> = {
        guilds: [{ id: "guild-one", label: "Community", detail: null }],
        channels: [{ id: "C1", label: "#ops", detail: null }],
        users: [{ id: "U1", label: "Aria", detail: "@aria" }],
        bots: [{ id: "U0BOT1", label: "Security Scanner", detail: "@scanner" }],
        roles: [{ id: "role-one", label: "@Maintainer", detail: null }],
      };
      const entries = kind ? (entriesByKind[kind] ?? []) : [];
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ entries }) });
    });

    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/connections`, async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 201,
          contentType: "application/json",
          body: JSON.stringify(mockCreatedCommunicationConnection),
        });
        return;
      }
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([savedConnection]),
      });
    });

    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/connections/*`, async (route) => {
      const url = new URL(route.request().url());
      if (route.request().method() === "GET" && url.pathname.includes("/directory/")) {
        const kind = url.pathname.split("/directory/")[1];
        const entries =
          {
            guilds: [{ id: "guild-one", label: "Community", detail: null }],
            channels: [{ id: "channel-one", label: "#general", detail: null }],
            users: [{ id: "user-one", label: "Aria", detail: null }],
            bots: [{ id: "U0BOT1", label: "Security Scanner", detail: "@scanner" }],
            roles: [{ id: "role-one", label: "@Maintainer", detail: null }],
          }[kind] ?? [];
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(entries) });
        return;
      }
      if (route.request().method() !== "GET" && route.request().method() !== "PATCH") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          route.request().method() === "PATCH"
            ? mockUpdatedCommunicationConnection
            : { ...savedConnection, id: COMMUNICATION_CONNECTION_ID },
        ),
      });
    });

    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/connections/*/summary`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...mockCommunicationConnectionSummary,
          connection: { ...mockCommunicationConnectionSummary.connection, ...connection },
        }),
      });
    });

    await this.page.route(`**/api/v1/organizations/*/agents/${agentId}/connections/*/journal?*`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const url = new URL(route.request().url());
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          url.searchParams.get("kind") === "connection"
            ? mockCommunicationConnectionJournalPage
            : url.searchParams.has("delivery_id")
              ? url.searchParams.get("page") === "2"
                ? mockCommunicationDeliveryLifecyclePage2
                : mockCommunicationDeliveryLifecyclePage
              : deliveryJournal,
        ),
      });
    });

    await this.page.route(new RegExp(`/agents/${agentId}/connections/[^/]+/directory/[^/?]+`), async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const kind = new URL(route.request().url()).pathname.split("/directory/")[1];
      const entries =
        {
          guilds: [{ id: "guild-one", label: "Community", detail: null }],
          channels: [{ id: "channel-one", label: "#general", detail: null }],
          users: [{ id: "user-one", label: "Aria", detail: null }],
          bots: [{ id: "U0BOT1", label: "Security Scanner", detail: "@scanner" }],
          roles: [{ id: "role-one", label: "@Maintainer", detail: null }],
        }[kind] ?? [];
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(entries) });
    });
  }
}
