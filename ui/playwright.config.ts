import { defineConfig, devices } from "@playwright/test";

const PORT = 3003;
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
      // In CI, serve a production build: `next dev` compiles routes on-demand on first
      // hit, and under a constrained runner that first-hit latency flakes late-in-suite
      // routes (e.g. /set-password, /forgot-password). A prebuilt server has no compile
      // step, so route timing is deterministic. Locally we keep `next dev` for fast DX.
      command: isCI
        ? `pnpm exec next build && pnpm exec next start -p ${PORT}`
        : `pnpm exec next dev -p ${PORT}`,
      url: baseURL,
      reuseExistingServer: false,
      timeout: (isCI ? 240 : 120) * 1000,
      env: {
        NEXT_PUBLIC_E2E: "true",
        NEXT_PUBLIC_BACKEND_URL: `http://127.0.0.1:${STUB_BACKEND_PORT}`,
        // Distinct distDir so this dev server's lock file doesn't collide with a
        // manually-run `pnpm dev` in the same project directory (see next.config.ts).
        ...(isCI ? {} : { NEXT_DIST_DIR: ".next-e2e" }),
      },
    },
  ],
});
