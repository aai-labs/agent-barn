import type { Page, Route } from "@playwright/test";

export const JEV = "openrouter/typesafe/jev-1.14";
export const LUNA = "openai/gpt-6-luna";
export const DECISION_OPTIONS = [
  { value: JEV, label: "TypeSafe: Jev 1.14", connection: "OpenRouter" },
  { value: LUNA, label: "gpt-6-luna", connection: "OpenAI" },
];

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

export class DecisionDataSupport {
  constructor(private page: Page) {}

  async interceptPlatformSettings({ model = JEV, available = true, options = DECISION_OPTIONS } = {}) {
    const writes: unknown[] = [];
    let current = model;
    let isAvailable = available;
    await this.page.route("**/api/v1/platform/settings/decisions/models", (route) =>
      json(route, 200, options),
    );
    await this.page.route("**/api/v1/platform/settings/decisions", async (route) => {
      if (route.request().method() === "PUT") {
        const payload = route.request().postDataJSON();
        writes.push(payload);
        current = payload.model;
        isAvailable = true;
      }
      return json(route, 200, { model: current, updated_at: null, available: isAvailable });
    });
    return { writes };
  }
}
