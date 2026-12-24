import { defineConfig, devices } from "@playwright/test";

const PORT = Number(process.env.E2E_PORT ?? 3003);
const STUB_BACKEND_PORT = 3013;
const baseURL = `http://127.0.0.1:${PORT}`;
const isCI = !!process.env.CI;

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: true,
  forbidOnly: true,
  retries: isCI ? 2 : 0,
  workers: 2,
  timeout: 90 * 1000,
  expect: {
    timeout: 15 * 1000,
  },
  reporter: "list",
  use: {
    baseURL,
    actionTimeout: 15 * 1000,
    navigationTimeout: 30 * 1000,
    trace: isCI ? "retain-on-failure" : "off",
    screenshot: "only-on-failure",
    video: "off",
  },
  projects: [
    {
      name: "setup",
      testMatch: /.*\.setup\.ts/,
    },
    {
      name: "chromium",
      dependencies: ["setup"],
      use: {
        ...devices["Desktop Chrome"],
      },
    },
  ],
  webServer: [
    {
      command: "node tests/support/stub-backend.mjs",
      port: STUB_BACKEND_PORT,
      reuseExistingServer: false,
      env: { STUB_BACKEND_PORT: String(STUB_BACKEND_PORT) },
    },
    {
      // In CI, serve a production build: the dev server transforms modules on first
      // request, and under a constrained runner that first-hit latency flakes
      // late-in-suite routes. Locally the dev server keeps the edit loop fast.
      command: isCI
        ? `bun --bun vite build && bun --bun vite preview --port ${PORT} --host 127.0.0.1`
        : `bun --bun vite --port ${PORT} --host 127.0.0.1`,
      url: baseURL,
      reuseExistingServer: false,
      timeout: (isCI ? 240 : 120) * 1000,
      env: {
        BACKEND_URL: `http://127.0.0.1:${STUB_BACKEND_PORT}`,
      },
    },
  ],
});
