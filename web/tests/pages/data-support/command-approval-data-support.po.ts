import { Page } from "@playwright/test";

export class CommandApprovalDataSupport {
  constructor(private page: Page) {}

  /** Stateful mock: revoking a command removes it and records what was sent. As in a real
   * Agent, a revoke restarts it, so listing fails until it is back. */
  async interceptCommandApprovalRequests({ agentId, patterns }: { agentId: string; patterns: string[] }) {
    const base = `**/api/v1/organizations/*/agents/${agentId}/command-approvals`;
    const current = [...patterns];
    const revoked: string[] = [];

    await this.page.route(base, (route) =>
      revoked.length
        ? route.fulfill({ status: 503, json: { detail: "The Agent couldn't be reached. Try again in a moment." } })
        : route.fulfill({ json: { patterns: current } }),
    );
    await this.page.route(`${base}/revoke`, async (route) => {
      const { pattern } = route.request().postDataJSON() as { pattern: string };
      revoked.push(pattern);
      current.splice(current.indexOf(pattern), 1);
      await route.fulfill({ status: 204, body: "" });
    });
    return { revoked };
  }
}
