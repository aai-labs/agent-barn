import { Page } from "@playwright/test";

import { TEST_ORG_ID } from "../../constants";

type SlackLinkMock = Record<string, unknown> & { id: string };

/** Stateful mock of one Organization's Slack links for the signed-in Member. */
export class SlackLinkDataSupport {
  constructor(private page: Page) {}

  async interceptSlackLinkRequests({
    organizationId = TEST_ORG_ID,
    links: initialLinks = [],
    listStatus = 200,
    requests = {},
  }: {
    organizationId?: string;
    links?: SlackLinkMock[];
    listStatus?: number;
    /** Links sent in Slack, by their secret: what each would link the Member to. */
    requests?: Record<string, Record<string, unknown>>;
  } = {}) {
    const base = `**/api/v1/organizations/${organizationId}/slack-links`;
    const state = {
      links: [...initialLinks],
      listStatus,
      listRequests: 0,
      deletedIds: [] as string[],
      /** Secrets sent to the API, in the order it got them. */
      tokens: [] as string[],
      requests: { ...requests },
    };
    const gone = {
      detail:
        "This link has expired or was already used. For a new one, ask an Agent of the Organization in Slack to link your Slack account.",
    };

    await this.page.route(base, async (route) => {
      if (route.request().method() === "POST") {
        const { token } = route.request().postDataJSON() as { token: string };
        state.tokens.push(token);
        const request = state.requests[token];
        if (!request) {
          await route.fulfill({ status: 404, json: gone });
          return;
        }
        delete state.requests[token];
        const link = {
          id: `51ac0000-0000-4000-8000-${String(state.links.length + 10).padStart(12, "0")}`,
          slack_team_id: request.slack_team_id,
          slack_team_name: request.slack_team_name,
          slack_user_id: request.slack_user_id,
          slack_user_name: request.slack_user_name,
          method: "COMMAND",
          created_at: "2026-11-25T10:00:00Z",
        };
        state.links = [...state.links, link];
        await route.fulfill({ status: 201, json: link });
        return;
      }
      if (route.request().method() !== "GET") return route.fallback();
      state.listRequests += 1;
      if (state.listStatus >= 400) {
        await route.fulfill({ status: state.listStatus, json: { detail: "Unable to load Slack links" } });
        return;
      }
      await route.fulfill({ json: state.links });
    });
    await this.page.route(`${base}/requests/lookup`, async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      const { token } = route.request().postDataJSON() as { token: string };
      state.tokens.push(token);
      const request = state.requests[token];
      await route.fulfill(request ? { json: request } : { status: 404, json: gone });
    });
    await this.page.route(`${base}/*`, async (route) => {
      if (route.request().method() !== "DELETE") return route.fallback();
      const linkId = new URL(route.request().url()).pathname.split("/").pop() ?? "";
      if (!state.links.some((link) => link.id === linkId)) {
        await route.fulfill({ status: 404, json: { detail: "Slack link not found" } });
        return;
      }
      state.deletedIds.push(linkId);
      state.links = state.links.filter((link) => link.id !== linkId);
      await route.fulfill({ status: 204 });
    });

    return {
      setListStatus: (status: number) => {
        state.listStatus = status;
      },
      listRequests: () => state.listRequests,
      deletedIds: () => [...state.deletedIds],
      tokens: () => [...state.tokens],
      links: () => [...state.links],
    };
  }
}
