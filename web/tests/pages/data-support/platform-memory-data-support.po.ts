import { Page } from "@playwright/test";

export class PlatformMemoryDataSupport {
  constructor(private page: Page) {}
  async intercept({
    readStatus = 200,
    saveStatus = 200,
    modelsStatus = 200,
  } = {}) {
    let model = "openrouter/openai/gpt-4.1-mini";
    const writes: unknown[] = [];
    const reads: string[] = [];
    let failure = saveStatus;
    await this.page.route(
      "**/api/v1/platform/settings/agent-memory/models",
      (route) => {
        reads.push("models");
        return route.fulfill({
          status: modelsStatus,
          contentType: "application/json",
          body: JSON.stringify(
            modelsStatus === 200
              ? [
                  {
                    value: "openrouter/openai/gpt-4.1-mini",
                    label: "GPT-4.1 mini",
                    connection: "OpenRouter",
                  },
                  {
                    value: "openrouter/anthropic/alternate",
                    label: "Alternate model",
                    connection: "OpenRouter",
                  },
                ]
              : { detail: "Model catalog unavailable" },
          ),
        });
      },
    );
    await this.page.route(
      "**/api/v1/platform/settings/agent-memory",
      async (route) => {
        if (route.request().method() === "GET") reads.push("settings");
        if (route.request().method() === "PUT") {
          const payload = route.request().postDataJSON();
          writes.push(payload);
          if (failure >= 400)
            return route.fulfill({
              status: failure,
              contentType: "application/json",
              body: JSON.stringify({
                detail:
                  "The model could not be enabled. Your setting was not changed.",
              }),
            });
          model = payload.model;
        }
        return route.fulfill({
          status: readStatus,
          contentType: "application/json",
          body: JSON.stringify(
            readStatus === 200
              ? { model, updated_at: null }
              : { detail: "Settings unavailable" },
          ),
        });
      },
    );
    return {
      writes,
      reads,
      allowSave: () => {
        failure = 200;
      },
    };
  }
}
