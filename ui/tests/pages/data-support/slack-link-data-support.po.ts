import { Page } from "@playwright/test";

import { TEST_ORG_ID } from "../../constants";

const TEN_MINUTES_MS = 10 * 60 * 1000;

type SlackLinkMock = Record<string, unknown> & { id: string };

/** Stateful mock of one Organization's Slack links for the signed-in Member. */
export class SlackLinkDataSupport {
  constructor(private page: Page) {}

  async interceptSlackLinkRequests({
    organizationId = TEST_ORG_ID,
    links: initialLinks = [],
    codes = ["K7QM-3XPA", "R2DN-8WLT"],
    codeLifetimeMs = TEN_MINUTES_MS,
    listStatus = 200,
  }: {
    organizationId?: string;
    links?: SlackLinkMock[];
    codes?: string[];
    codeLifetimeMs?: number;
    listStatus?: number;
  } = {}) {
    const base = `**/api/v1/organizations/${organizationId}/slack-links`;
    const state = {
      links: [...initialLinks],
      listStatus,
      listRequests: 0,
      issuedCodes: 0,
      deletedIds: [] as string[],
    };

    await this.page.route(base, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      state.listRequests += 1;
      if (state.listStatus >= 400) {
        await route.fulfill({ status: state.listStatus, json: { detail: "Unable to load Slack links" } });
        return;
      }
      await route.fulfill({ json: state.links });
    });
    await this.page.route(`${base}/codes`, async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      const code = codes[state.issuedCodes % codes.length];
      state.issuedCodes += 1;
      await route.fulfill({
        status: 201,
        json: { code, expires_at: new Date(Date.now() + codeLifetimeMs).toISOString() },
      });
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
      /** What the Member's message in Slack does: a new link appears. */
      addLink: (link: SlackLinkMock) => {
        state.links = [...state.links, link];
      },
      setListStatus: (status: number) => {
        state.listStatus = status;
      },
      listRequests: () => state.listRequests,
      issuedCodes: () => state.issuedCodes,
      deletedIds: () => [...state.deletedIds],
    };
  }
}
