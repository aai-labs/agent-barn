import { expect, test } from "@playwright/test";

import { DataSupport } from "../pages/data-support/data-support.po";
import {
  ENV_ACME_ID,
  ENV_ADA_ID,
  ENV_NO_PROOF_ID,
  ENV_ORPHAN_ID,
  mockEnvironmentHealth,
  volumeUsage,
} from "../pages/data-support/environment-health-data-support.po";
import { EnvironmentHealthPage } from "../pages/environment-health-page.po";

const GIB = 1024 ** 3;

test.describe("Platform environment health (platform_admin)", () => {
  let healthPage: EnvironmentHealthPage;
  let data: DataSupport;

  test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 1440, height: 900 } });

  test.beforeEach(async ({ page }) => {
    healthPage = new EnvironmentHealthPage(page);
    data = new DataSupport(page);

    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.users.interceptGetOrganizationsRequest();
  });

  test("shows a full storage quota as the reason agents fail to start", async () => {
    await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto();

    await expect(healthPage.heading()).toBeVisible();
    await expect(healthPage.level()).toHaveAttribute("data-level", "critical");
    await expect(healthPage.capacityLine("requests.storage")).toHaveAttribute("data-level", "critical");
    await expect(healthPage.capacityLine("requests.storage")).toContainText("30 GiB");
    await expect(healthPage.capacityWarning()).toContainText("New agents can't get a volume");
    await expect(healthPage.capacityLine("pods")).toContainText("No quota entered");
    await expect(healthPage.capacityLine("persistentvolumeclaims")).toHaveAttribute("data-level", "critical");
    await expect(healthPage.capacityLine("persistentvolumeclaims")).toContainText("100% of 60");
    await expect(healthPage.capacityLine("services")).toContainText("No quota entered");

    await healthPage.goto("agents");
    await expect(healthPage.failedAgents().first()).toBeVisible();
    const [failed] = await healthPage.failedAgents().all();
    await expect(failed).toContainText("Cy");
    await expect(failed).toContainText("requests.storage: requested 1Gi, used 30Gi, limit 30Gi");
  });

  test("each part has its own address and asks only for itself", async ({ page }) => {
    const asked = await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto();
    await expect(healthPage.level()).toBeVisible();
    await expect(healthPage.parts().getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
    // The overview's own figures, and its level beside them.
    expect(new Set(asked)).toEqual(new Set(["overview", "status"]));

    await healthPage.parts().getByRole("link", { name: "Storage" }).click();
    await expect(page).toHaveURL(/\/environment-health\/storage$/);
    await expect(healthPage.section("volumes")).toBeVisible();
    await expect(healthPage.level()).toHaveCount(0);
    expect(new Set(asked)).toEqual(new Set(["overview", "status", "storage"]));
  });

  test("opened at a part, the page asks for that part alone", async ({ page }) => {
    const asked = await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto("workloads");
    await expect(healthPage.section("workloads")).toBeVisible();
    await page.waitForLoadState("networkidle");

    expect(asked).toEqual(["workloads"]);
  });

  test("capacity and services show while the level is still being worked out", async ({ page }) => {
    await data.environmentHealth.interceptEnvironmentHealth();
    let answer: () => void = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    await page.route(/\/api\/v1\/platform\/environment-health\/status$/, async (route) => {
      await answered;
      await route.fulfill({ json: mockEnvironmentHealth() });
    });

    await healthPage.goto();

    await expect(healthPage.capacityLine("requests.storage")).toBeVisible();
    await expect(page.getByTestId("environment-level-loading")).toContainText(
      "Checking every part of the environment…",
    );
    await expect(healthPage.level()).toHaveCount(0);

    answer();
    await expect(healthPage.level()).toHaveAttribute("data-level", "critical");
    await expect(page.getByTestId("environment-level-loading")).toHaveCount(0);
  });

  test("a level that can't be worked out leaves capacity and services, and can be asked again", async ({ page }) => {
    await data.environmentHealth.interceptEnvironmentHealth();
    let failing = true;
    await page.route(/\/api\/v1\/platform\/environment-health\/status$/, (route) =>
      failing
        ? route.fulfill({ status: 500, json: { detail: "Environment health is unavailable" } })
        : route.fulfill({ json: mockEnvironmentHealth() }),
    );

    await healthPage.goto();

    await expect(page.getByTestId("environment-level-error")).toContainText("We couldn't work out the overall level");
    await expect(healthPage.capacityLine("requests.storage")).toBeVisible();
    await expect(healthPage.section("services")).toBeVisible();

    failing = false;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(healthPage.level()).toHaveAttribute("data-level", "critical");
  });

  test("a part that takes long to load says it is still reading", async ({ page }) => {
    let answer: () => void = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    await page.route(/\/api\/v1\/platform\/environment-health\/agents$/, async (route) => {
      await answered;
      await route.fulfill({ json: mockEnvironmentHealth() });
    });

    await healthPage.goto("agents");

    // The title and the links between parts show at once, the part's own place beneath them.
    await expect(healthPage.heading()).toBeVisible();
    await expect(healthPage.parts().getByRole("link", { name: "Agents" })).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("environment-loading")).toHaveAttribute("aria-busy", "true");
    await expect(page.getByTestId("environment-loading")).toContainText("Still reading the cluster", {
      timeout: 8_000,
    });

    answer();
    await expect(healthPage.failedAgents().first()).toBeVisible();
    await expect(page.getByTestId("environment-loading")).toHaveCount(0);
  });

  test("refresh asks again for every part on screen, the level included", async () => {
    const asked = await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto();
    await expect(healthPage.level()).toBeVisible();
    await expect.poll(() => asked.length).toBe(2);

    await healthPage.refreshButton().click();

    await expect.poll(() => [...asked].sort()).toEqual(["overview", "overview", "status", "status"]);
  });

  test("the overview points to the parts that need a look", async ({ page }) => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({ attention: ["agents", "storage"] }),
    });

    await healthPage.goto();

    await expect(healthPage.attention()).toHaveText("Look at Agents, Storage.");
    await healthPage.attention().getByRole("link", { name: "Agents" }).click();
    await expect(page).toHaveURL(/\/environment-health\/agents$/);
    await expect(healthPage.failedAgents()).toHaveCount(1);
  });

  test("asks nothing about the administrator's own organization", async ({ page }) => {
    await data.environmentHealth.interceptEnvironmentHealth();
    const organizationReads: string[] = [];
    page.on("request", (request) => {
      const { pathname } = new URL(request.url());
      if (pathname.startsWith("/api/v1/organizations/")) organizationReads.push(pathname);
    });

    await healthPage.goto();
    await expect(healthPage.level()).toBeVisible();
    await page.waitForLoadState("networkidle");

    expect(organizationReads).toEqual([]);
  });

  test("names agents with their organization and links only to Platform pages", async ({ page }) => {
    await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto("workloads");

    const issue = healthPage.podIssues().first();
    await expect(issue).toContainText("CrashLoopBackOff · restarted 6 times · last stopped: OOMKilled");
    await expect(issue).toContainText("Ada");
    await expect(issue.getByRole("link", { name: "Acme" })).toHaveAttribute(
      "href",
      `/dashboard/platform/organizations/${ENV_ACME_ID}`,
    );
    await expect(page.locator('a[href*="/agents/"]')).toHaveCount(0);

    await healthPage.goto("agents");
    await expect(healthPage.unhealthyRuntimes()).toContainText("never connected");
    await expect(healthPage.unhealthyRuntimes()).toContainText("The pod itself looks ready");
    // No link anywhere on the page leads into an Organization's own agent pages.
    await expect(page.locator('a[href*="/agents/"]')).toHaveCount(0);
  });

  test("a service OOM-killed through the week is listed with its restarts in the window", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        workloads: {
          pods_total: 10,
          pods_ready: 10,
          issues: [
            {
              pod_name: "rabbitmq-0",
              workload_name: "rabbitmq",
              kind: "infrastructure",
              agent: null,
              phase: "Running",
              ready: true,
              restart_count: 15,
              restarts_in_window: 15,
              repeatedly_restarting: true,
              oom_killed: true,
              termination_reason: "OOMKilled",
              last_restart_at: "2026-10-18T12:00:00Z",
              created_at: "2026-10-01T12:00:00Z",
            },
          ],
        },
      }),
    });

    await healthPage.goto("workloads");

    await expect(healthPage.podIssues().first()).toContainText(
      "Running · restarted 15 times in the last 7 days · ran out of memory",
    );
    await expect(healthPage.podIssues().first()).not.toContainText("last stopped: OOMKilled");
    await expect(healthPage.section("workloads")).toContainText("ran out of memory in the last 7 days");
  });

  test("shows the deployed build, how long ago it rolled out, and services left behind", async ({ page }) => {
    const sixDaysAgo = new Date(Date.now() - 6 * 86_400_000 - 60_000).toISOString();
    const sha = "7f306e1b4c2d9a8e5f60718293a4b5c6d7e8f901";
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        deployed: { build_sha: sha, rolled_out_at: sixDaysAgo, mixed: true, behind: ["agentbarn-gateway"] },
        services: [
          {
            name: "agentbarn-gateway",
            kind: "Deployment",
            desired_replicas: 1,
            ready_replicas: 1,
            level: "warning",
            build_sha: "0123456789abcdef",
            rollout: "stuck",
            rolled_out_at: null,
          },
          {
            name: "agentbarn-api",
            kind: "Deployment",
            desired_replicas: 1,
            ready_replicas: 1,
            level: "ok",
            build_sha: sha,
            rollout: "complete",
            rolled_out_at: sixDaysAgo,
          },
        ],
      }),
    });

    await healthPage.goto();

    const deployed = page.getByTestId("environment-deployed");
    await expect(deployed).toContainText("Build 7f306e1");
    await expect(deployed).toContainText("rolled out 6 days ago");
    await expect(deployed).toContainText("agentbarn-gateway is on another build");
    await expect(page.getByTestId("service-agentbarn-gateway")).toContainText("Rollout stuck");
    await expect(page.getByTestId("service-agentbarn-gateway")).toContainText("0123456");
  });

  test("lists failing and stalled scheduled jobs first, with when they last worked", async () => {
    const minutesAgo = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        cron_jobs: [
          {
            name: "agentbarn-restore-point-schedule",
            schedule: "2-59/5 * * * *",
            state: "failing",
            running: false,
            last_scheduled_at: minutesAgo(3),
            last_successful_at: minutesAgo(6 * 24 * 60),
            last_failed_at: minutesAgo(2),
          },
          {
            name: "agentbarn-cost-sync",
            schedule: "6-59/15 * * * *",
            state: "stalled",
            running: false,
            last_scheduled_at: minutesAgo(40 * 60),
            last_successful_at: minutesAgo(40 * 60),
            last_failed_at: null,
          },
          {
            name: "agentbarn-event-reconciler",
            schedule: "*/5 * * * *",
            state: "ok",
            running: true,
            last_scheduled_at: minutesAgo(1),
            last_successful_at: minutesAgo(4),
            last_failed_at: null,
          },
        ],
      }),
    });

    await healthPage.goto("workloads");

    const failing = healthPage.cronJob("agentbarn-restore-point-schedule");
    await expect(failing).toHaveAttribute("data-state", "failing");
    await expect(failing).toContainText("Last run failed");
    await expect(failing).toContainText("last succeeded 6 days ago");
    await expect(healthPage.cronJob("agentbarn-cost-sync")).toContainText("No successful run in over a day");
    await expect(healthPage.cronJob("agentbarn-event-reconciler")).toContainText("Running now");
  });

  test("counts the agents whose scheduled backups fail or are overdue and names the worst", async () => {
    const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();
    const ada = {
      agent_id: ENV_ADA_ID,
      agent_name: "Ada",
      organization_id: ENV_ACME_ID,
      organization_name: "Acme",
      status: "RUNNING",
    };
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        backups: {
          enabled: true,
          interval_minutes: 360,
          failure_window_hours: 24,
          running_agents: 58,
          failed_total: 41,
          overdue_total: 12,
          failed: [{ agent: ada, failures: 2, last_failed_at: hoursAgo(1) }],
          overdue: [
            { agent: { ...ada, agent_id: ENV_ORPHAN_ID, agent_name: "Bo" }, last_backup_at: hoursAgo(50) },
            {
              agent: { ...ada, agent_id: "019f0000-0000-7000-8000-0000000000c1", agent_name: "Cy" },
              last_backup_at: null,
            },
          ],
        },
      }),
    });

    await healthPage.goto("agents");

    const backups = healthPage.backups();
    await expect(backups).toContainText("Every 6 hours");
    await expect(backups.getByTestId("backups-summary")).toHaveText(
      "41 of 58 running agents failed a backup in the last 24 hours · 12 more are overdue",
    );
    await expect(backups).toContainText("Showing 3 of 53");
    await expect(backups.getByTestId("backup-failed").first()).toContainText("Ada");
    await expect(backups.getByTestId("backup-failed").first()).toContainText("2 failed in the last 24 hours");
    await expect(backups.getByTestId("backup-overdue").first()).toContainText("last backed up 2 days ago");
    await expect(backups.getByTestId("backup-overdue").nth(1)).toContainText("never backed up");
  });

  test("says why an overdue backup is held up by restore point storage", async () => {
    const ada = {
      agent_id: ENV_ADA_ID,
      agent_name: "Ada",
      organization_id: ENV_ACME_ID,
      organization_name: "Acme",
      status: "RUNNING",
    };
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        backups: {
          enabled: true,
          interval_minutes: 360,
          failure_window_hours: 24,
          running_agents: 10,
          failed_total: 0,
          overdue_total: 2,
          storage_refused_total: 1,
          failed: [],
          overdue: [
            { agent: ada, last_backup_at: null, storage_refusal: "agent_full" },
            {
              agent: { ...ada, agent_id: ENV_ORPHAN_ID, agent_name: "Bo" },
              last_backup_at: null,
              storage_refusal: null,
            },
          ],
        },
      }),
    });

    await healthPage.goto("agents");

    const backups = healthPage.backups();
    await expect(backups.getByTestId("backups-summary")).toHaveText(
      "2 of 10 running agents are overdue for a backup · 1 held up by restore point storage",
    );
    await expect(backups.getByTestId("backup-overdue").first()).toContainText(
      "held up: its restore points are at their storage limit",
    );
    await expect(backups.getByTestId("backup-overdue").nth(1).getByTestId("backup-storage-refusal")).toHaveCount(0);
  });

  test("says a failing agent's and a due agent's next backup is held up by storage", async () => {
    const ada = {
      agent_id: ENV_ADA_ID,
      agent_name: "Ada",
      organization_id: ENV_ACME_ID,
      organization_name: "Acme",
      status: "RUNNING",
    };
    const bo = { ...ada, agent_id: ENV_ORPHAN_ID, agent_name: "Bo" };
    const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000 - 60_000).toISOString();
    const base = { enabled: true, interval_minutes: 360, failure_window_hours: 24, running_agents: 10 };
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        backups: {
          ...base,
          failed_total: 1,
          overdue_total: 0,
          held_up_total: 1,
          storage_refused_total: 2,
          failed: [{ agent: ada, failures: 1, last_failed_at: hoursAgo(7), storage_refusal: "agent_full" }],
          overdue: [],
          held_up: [{ agent: bo, last_backup_at: hoursAgo(11), storage_refusal: "garage_full" }],
        },
      }),
    });

    await healthPage.goto("agents");

    const backups = healthPage.backups();
    await expect(backups.getByTestId("backups-summary")).toHaveText(
      "1 of 10 running agents failed a backup in the last 24 hours · 2 held up by restore point storage",
    );
    await expect(backups.getByTestId("backup-failed")).toContainText(
      "held up: its restore points are at their storage limit",
    );
    await expect(backups.getByTestId("backup-held-up")).toContainText(
      "Due · last backed up 11 h ago · held up: Garage is low on free space",
    );
  });

  test("says backups are held up by storage when none has failed or is overdue yet", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        backups: {
          enabled: true,
          interval_minutes: 360,
          failure_window_hours: 24,
          running_agents: 10,
          failed_total: 0,
          overdue_total: 0,
          held_up_total: 1,
          storage_refused_total: 1,
          failed: [],
          overdue: [],
          held_up: [
            {
              agent: {
                agent_id: ENV_ADA_ID,
                agent_name: "Ada",
                organization_id: ENV_ACME_ID,
                organization_name: "Acme",
                status: "RUNNING",
              },
              last_backup_at: null,
              storage_refusal: "unavailable",
            },
          ],
        },
      }),
    });

    await healthPage.goto("agents");

    const backups = healthPage.backups();
    await expect(backups.getByTestId("backups-summary")).toHaveText(
      "1 of 10 running agents has its next backup held up by restore point storage",
    );
    await expect(backups.getByTestId("backup-held-up")).toContainText(
      "Due · never backed up · held up: Garage can't be reached",
    );
  });

  test("lists agents no one has written to as cleanup candidates, with what they hold", async () => {
    const daysAgo = (days: number) => new Date(Date.now() - days * 86_400_000 - 60_000).toISOString();
    const ada = {
      agent_id: ENV_ADA_ID,
      agent_name: "Ada",
      organization_id: ENV_ACME_ID,
      organization_name: "Acme",
      status: "RUNNING",
    };
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        idle_after_days: 14,
        idle_agents: [
          {
            agent: { ...ada, agent_id: ENV_ORPHAN_ID, agent_name: "Cy", status: "STOPPED" },
            last_user_message_at: null,
            last_call_at: null,
            holds_pod: false,
            volume_claims: 1,
            requested_bytes: GIB,
            restore_points: 0,
            restore_point_bytes: 0,
          },
          {
            agent: ada,
            last_user_message_at: daysAgo(21),
            last_call_at: new Date(Date.now() - 3_600_000).toISOString(),
            holds_pod: true,
            volume_claims: 2,
            requested_bytes: 3 * GIB,
            restore_points: 4,
            restore_point_bytes: 512 * 1024 ** 2,
          },
        ],
      }),
    });

    await healthPage.goto("agents");

    await expect(healthPage.section("idle")).toContainText("no message from anyone in 14 days");
    const [cy, adaRow] = await healthPage.idleAgents().all();
    await expect(cy).toContainText("Cy");
    await expect(cy).toContainText("Never written to");
    await expect(cy).toContainText("1 volume · 1 GiB");
    await expect(adaRow).toContainText("Last message from a person 21 days ago");
    await expect(adaRow).toContainText("Running pod");
    await expect(adaRow).toContainText("2 volumes · 3 GiB");
    await expect(adaRow).toContainText("4 restore points · 512 MiB");
    await expect(adaRow).toContainText("last model call 1 h ago");
  });

  test("a long list shows the first five and the rest on request, and says how many there are", async () => {
    const idleAgent = (n: number) => ({
      agent: {
        agent_id: `019f0000-0000-7000-8000-0000000001${String(n).padStart(2, "0")}`,
        agent_name: `Helper ${n}`,
        organization_id: ENV_ACME_ID,
        organization_name: "Acme",
        status: "RUNNING",
      },
      last_user_message_at: null,
      last_call_at: null,
      holds_pod: false,
      volume_claims: 0,
      requested_bytes: 0,
      restore_points: 0,
      restore_point_bytes: 0,
    });
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        idle_agents: Array.from({ length: 7 }, (_, n) => idleAgent(n + 1)),
        totals: { idle_agents: 130 },
      }),
    });

    await healthPage.goto("agents");

    const idle = healthPage.section("idle");
    await expect(healthPage.idleAgents()).toHaveCount(5);
    await idle.getByRole("button", { name: "Show all 130" }).click();
    await expect(healthPage.idleAgents()).toHaveCount(7);
    // Past what the page was sent, it says so rather than pretending the list is whole.
    await expect(idle).toContainText("Showing 7 of 130");
    await idle.getByRole("button", { name: "Show fewer" }).click();
    await expect(healthPage.idleAgents()).toHaveCount(5);
  });

  test("links to the job engine dashboard in a new tab only where the environment has one", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({ job_engine_dashboard_url: "https://jobs.example.com" }),
    });

    await healthPage.goto("workloads");

    const link = healthPage.jobEngineLink();
    await expect(link).toHaveAttribute("href", "https://jobs.example.com");
    await expect(link).toHaveAttribute("target", "_blank");
    await expect(link).toHaveAttribute("rel", "noopener noreferrer");
    await expect(healthPage.section("scheduled")).toContainText("Job engine dashboard");
    await expect(healthPage.section("scheduled")).toContainText(
      "The platform's jobs run on the job engine, not as Kubernetes CronJobs, so they are not listed here. Their runs are in the job engine dashboard.",
    );
    await expect(healthPage.section("scheduled")).not.toContainText("No scheduled jobs found");
  });

  test("shows no job engine link where the environment gives it no address", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({ body: mockEnvironmentHealth() });

    await healthPage.goto("workloads");

    await expect(healthPage.section("scheduled")).toContainText("which has no address in this environment");
    await expect(healthPage.jobEngineLink()).toHaveCount(0);
  });

  test("says when scheduled backups are switched off", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({ backups: { enabled: false, interval_minutes: 0, failed: [], overdue: [] } }),
    });

    await healthPage.goto("agents");

    await expect(healthPage.backups()).toContainText("Scheduled backups are switched off");
  });

  test("says when scheduled jobs may not be read", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        sources: [
          { source: "pods", state: "available" },
          { source: "cron_jobs", state: "forbidden" },
        ],
        cron_jobs: [],
      }),
    });

    await healthPage.goto("workloads");

    await expect(healthPage.section("scheduled")).toContainText("not permitted for the service account");
  });

  test("says when whether each scheduled job last worked cannot be read", async () => {
    const minutesAgo = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        sources: [
          { source: "pods", state: "available" },
          { source: "cron_jobs", state: "available" },
          { source: "jobs", state: "unavailable" },
        ],
        cron_jobs: [
          {
            name: "agentbarn-cost-sync",
            schedule: "6-59/15 * * * *",
            state: "ok",
            running: false,
            last_scheduled_at: minutesAgo(3),
            last_successful_at: minutesAgo(30),
            last_failed_at: null,
          },
        ],
      }),
    });

    await healthPage.goto("workloads");

    await expect(healthPage.section("scheduled")).toContainText(
      "Whether each job's latest run worked could not be read",
    );
  });

  test("breaks storage down by owner, and lists the orphaned claim once, with the leftovers", async () => {
    await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto("storage");

    await expect(healthPage.volumeGroup("infrastructure")).toContainText("10 GiB");
    await expect(healthPage.volumeGroup("orphaned")).toContainText("1 claim");
    await expect(healthPage.volumeGroup("stopped_agents")).toHaveCount(0);
    await expect(healthPage.volumeAttention()).toContainText("data-postgres-app-0");
    await expect(healthPage.volumeAttention()).toContainText("Pending");
    await expect(healthPage.volumeAttention()).not.toContainText(`agent-${ENV_ORPHAN_ID}`);
    await expect(healthPage.leftoverAgent("leftover")).toContainText(`agent-${ENV_ORPHAN_ID}`);
  });

  test("lists deleted agents' leftover objects apart from those with no proof", async () => {
    await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto("storage");

    await expect(healthPage.leftovers()).toContainText("from the daily leftover report");
    await expect(healthPage.leftoverAgent("leftover")).toContainText(`agent-${ENV_ORPHAN_ID}`);
    await expect(healthPage.leftoverAgent("leftover")).toContainText("Deployment, Volume, ConfigMap");
    await expect(healthPage.leftoverAgent("no_proof")).toContainText(`agent-${ENV_NO_PROOF_ID}`);
    await expect(healthPage.leftoverAgent("no_proof")).toContainText("No proof");
  });

  test("shows how full each volume is, fullest first, and marks those nearly full", async () => {
    const base = mockEnvironmentHealth();
    await data.environmentHealth.interceptEnvironmentHealth({
      body: {
        ...base,
        volumes: {
          ...(base.volumes as Record<string, unknown>),
          usage: [
            volumeUsage({ name: "data-postgres-app-0", group: "infrastructure", size: 10 * GIB, used: 9.2 * GIB }),
            volumeUsage({
              name: `agent-${ENV_ADA_ID}`,
              group: "active_agents",
              size: GIB,
              used: 0.8 * GIB,
              agent: true,
            }),
            volumeUsage({ name: "data-redis-0", group: "infrastructure", size: 2 * GIB, used: 0.5 * GIB }),
          ],
        },
        totals: { volume_usage: 3 },
      },
    });

    await healthPage.goto("storage");

    const rows = healthPage.volumeUsage();
    await expect(rows).toHaveCount(3);
    await expect(rows.nth(0)).toHaveAttribute("data-level", "critical");
    await expect(rows.nth(0)).toHaveAttribute("data-tone", "err");
    await expect(rows.nth(0)).toContainText("data-postgres-app-0");
    await expect(rows.nth(0)).toContainText("92%");
    await expect(rows.nth(0)).toContainText("9.2 GiB used");
    await expect(rows.nth(0)).toContainText("819 MiB free of 10 GiB");
    await expect(rows.nth(0).getByRole("meter")).toHaveAttribute("aria-valuenow", "92");
    await expect(rows.nth(1)).toHaveAttribute("data-level", "warning");
    await expect(rows.nth(1)).toContainText("Ada");
    await expect(rows.nth(2)).toHaveAttribute("data-level", "ok");
    await expect(rows.nth(2)).toContainText("25%");
  });

  test("a volume that can't be measured says why instead of showing a figure", async () => {
    const base = mockEnvironmentHealth();
    const notMeasured = (name: string, reason: string, group = "active_agents") => ({
      ...volumeUsage({ name, group, size: GIB, used: 0 }),
      size_bytes: null,
      used_bytes: null,
      available_bytes: null,
      used_ratio: null,
      level: "not_measured",
      not_measured: reason,
      source: null,
    });
    await data.environmentHealth.interceptEnvironmentHealth({
      body: {
        ...base,
        volumes: {
          ...(base.volumes as Record<string, unknown>),
          usage: [
            notMeasured("data-cache-0", "not_mounted", "infrastructure"),
            notMeasured("agent-local", "size_not_enforced"),
            notMeasured("agent-starting", "no_reading"),
            notMeasured("agent-stopped", "not_mounted", "stopped_agents"),
            notMeasured("restore-point-1", "not_mounted", "restore_points"),
            notMeasured("agent-gone", "not_mounted", "orphaned"),
          ],
        },
        totals: { volume_usage: 6 },
      },
    });

    await healthPage.goto("storage");
    await healthPage.section("volumes").getByRole("button", { name: "Show all 6" }).click();

    const rows = healthPage.volumeUsage();
    await expect(rows).toHaveCount(6);
    for (const row of await rows.all()) {
      await expect(row).toHaveAttribute("data-level", "not_measured");
      await expect(row).toContainText("Not measured");
      await expect(row.getByRole("meter")).toHaveCount(0);
      await expect(row).not.toContainText("%");
    }
    await expect(rows.nth(0)).toContainText("nothing running uses it");
    await expect(rows.nth(1)).toContainText("this storage doesn't enforce volume sizes");
    await expect(rows.nth(2)).toContainText("no reading yet");
    await expect(rows.nth(3)).toContainText("the agent is stopped");
    await expect(rows.nth(4)).toContainText("a restore point is read only when it's restored");
    await expect(rows.nth(5)).toContainText("its agent no longer exists");
  });

  test("a stopped agent's volume shows the last figure it reported and when", async () => {
    const base = mockEnvironmentHealth();
    const threeDaysAgo = new Date(Date.now() - 3 * 86_400_000 - 3_600_000).toISOString();
    await data.environmentHealth.interceptEnvironmentHealth({
      body: {
        ...base,
        volumes: {
          ...(base.volumes as Record<string, unknown>),
          usage: [
            {
              ...volumeUsage({ name: `agent-${ENV_ADA_ID}`, group: "stopped_agents", size: GIB, used: 0.8 * GIB }),
              source: "agent",
              last_measured_at: threeDaysAgo,
            },
          ],
        },
        totals: { volume_usage: 1 },
      },
    });

    await healthPage.goto("storage");

    const row = healthPage.volumeUsage().first();
    await expect(row).toHaveAttribute("data-level", "warning");
    await expect(row.getByRole("meter")).toHaveCount(1);
    await expect(row).toContainText("80%");
    await expect(row).toContainText("measured 3 days ago, while it was running");
    // Nothing is filling it while the agent is stopped, so it doesn't stand out as nearly full.
    await expect(row).toHaveAttribute("data-tone", "muted");
    await expect(row).not.toContainText("Not measured");
  });

  test("says when platform volumes can't be measured in this environment", async () => {
    const base = mockEnvironmentHealth();
    await data.environmentHealth.interceptEnvironmentHealth({
      body: {
        ...base,
        sources: [...(base.sources as unknown[]), { source: "kubelet", state: "forbidden" }],
      },
    });

    await healthPage.goto("storage");

    await expect(healthPage.sourcesNotice()).toContainText(
      "Platform volume usage not permitted for the service account",
    );
  });

  test("shows Garage's free space, what restore points take of it, and when it refuses new ones", async () => {
    await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto("storage");

    const garage = healthPage.garageStorage();
    await expect(garage).toHaveAttribute("data-level", "warning");
    await expect(garage).toContainText("New restore points go to Garage");
    await expect(garage.getByTestId("garage-usage")).toHaveText("400 GiB of 500 GiB used · 100 GiB free");
    await expect(garage.getByTestId("garage-restore-points")).toHaveText("Restore points: 4 archives · 271 GiB");
    await expect(garage.getByTestId("garage-refusing")).toHaveCount(0);
    await expect(garage.getByTestId("garage-transfers")).toHaveCount(0);

    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        garage: {
          restore_point_storage: "garage",
          total_bytes: 500 * GIB,
          available_bytes: 15 * GIB,
          used_bytes: 485 * GIB,
          ratio: 0.97,
          min_free_bytes: 20 * GIB,
          restore_points: 4,
          restore_point_bytes: 271 * GIB,
          level: "critical",
        },
      }),
    });
    await healthPage.goto("storage");

    await expect(garage.getByTestId("garage-refusing")).toContainText("new restore points are refused");
  });

  test("says when Garage's free space cannot be read and still counts its restore points", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        sources: [{ source: "garage", state: "unavailable" }],
        garage: {
          restore_point_storage: "pvc",
          total_bytes: null,
          available_bytes: null,
          used_bytes: null,
          ratio: null,
          min_free_bytes: 20 * GIB,
          restore_points: 0,
          restore_point_bytes: 0,
          level: "unknown",
        },
      }),
    });

    await healthPage.goto("storage");

    const garage = healthPage.garageStorage();
    await expect(garage).toContainText("New restore points go to a volume each");
    await expect(garage.getByTestId("garage-usage")).toHaveText("Free space not shown: could not be read.");
    await expect(garage.getByTestId("garage-restore-points")).toHaveText("Restore points: 0 archives · 0 B");
  });

  test("shows restore points moving off their volumes and moves that stopped", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        garage: {
          restore_point_storage: "garage",
          total_bytes: 500 * GIB,
          available_bytes: 100 * GIB,
          used_bytes: 400 * GIB,
          ratio: 0.8,
          min_free_bytes: 20 * GIB,
          restore_points: 4,
          restore_point_bytes: 271 * GIB,
          transfer_enabled: true,
          restore_points_on_volumes: 12,
          restore_points_moving: 1,
          transfers_stopped: 2,
          old_volumes_kept: 3,
          level: "warning",
        },
      }),
    });

    await healthPage.goto("storage");

    const garage = healthPage.garageStorage();
    await expect(garage.getByTestId("garage-transfers")).toHaveText(
      "Moving into Garage: 12 restore points on volumes · 1 moving · 3 old volumes kept",
    );
    await expect(garage.getByTestId("garage-transfers-stopped")).toContainText(
      "2 moves stopped after the last allowed attempt",
    );
  });

  for (const { storage, shown } of [
    { storage: "garage", shown: 1 },
    { storage: "pvc", shown: 0 },
  ] as const) {
    test(`with moves off and new restore points going to ${storage}, older ones on volumes are ${shown ? "counted" : "not called moves"}`, async () => {
      await data.environmentHealth.interceptEnvironmentHealth({
        body: mockEnvironmentHealth({
          garage: {
            restore_point_storage: storage,
            restore_points: 4,
            restore_point_bytes: 271 * GIB,
            transfer_enabled: false,
            restore_points_on_volumes: 12,
            level: "ok",
          },
        }),
      });

      await healthPage.goto("storage");

      const garage = healthPage.garageStorage();
      await expect(garage.getByTestId("garage-restore-points")).toBeVisible();
      await expect(garage.getByTestId("garage-transfers")).toHaveCount(shown);
      if (shown) {
        await expect(garage.getByTestId("garage-transfers")).toHaveText(
          "Moving into Garage (off): 12 restore points on volumes · 0 moving · 0 old volumes kept",
        );
      }
    });
  }

  test("says which parts the service account may not read instead of showing them empty", async () => {
    await data.environmentHealth.interceptEnvironmentHealth();

    await healthPage.goto();

    await expect(healthPage.sourcesNotice()).toContainText("Resource quota not permitted for the service account");
    await expect(healthPage.section("capacity")).toContainText("can't read the namespace's ResourceQuota");

    await healthPage.goto("workloads");
    await expect(healthPage.section("events")).toContainText("not permitted for the service account");
  });

  test("a readable quota is shown as the cluster's own figures", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        level: "ok",
        sources: [
          { source: "resource_quotas", state: "available" },
          { source: "pods", state: "available" },
        ],
        capacity: [
          {
            resource: "requests.storage",
            unit: "bytes",
            source: "quota",
            used: 12 * GIB,
            hard: 30 * GIB,
            ratio: 0.4,
            level: "ok",
          },
        ],
        failed_agents: [],
        unhealthy_runtimes: [],
        workloads: { pods_total: 3, pods_ready: 3, issues: [] },
        alerts: [],
      }),
    });

    await healthPage.goto();

    await expect(healthPage.level()).toHaveAttribute("data-level", "ok");
    await expect(healthPage.section("capacity")).toContainText("Read from the namespace's ResourceQuota");
    await expect(healthPage.capacityLine("requests.storage")).toContainText("40% of 30 GiB");
    await expect(healthPage.capacityWarning()).toHaveCount(0);

    await healthPage.goto("workloads");
    await expect(healthPage.section("workloads")).toContainText("Every pod is running normally");
  });

  test("a line that is quiet now but spiked in the last day says so", async () => {
    await data.environmentHealth.interceptEnvironmentHealth({
      body: mockEnvironmentHealth({
        level: "warning",
        capacity: [
          {
            resource: "limits.cpu",
            unit: "cores",
            source: "entered",
            used: 10,
            hard: 40,
            ratio: 0.25,
            peak: 39.6,
            peak_ratio: 0.99,
            level: "warning",
          },
          {
            resource: "pods",
            unit: "count",
            source: "entered",
            used: 24,
            hard: null,
            ratio: null,
            peak: 31,
            peak_ratio: null,
            level: "unknown",
          },
          {
            resource: "requests.storage",
            unit: "bytes",
            source: "entered",
            used: GIB,
            hard: 30 * GIB,
            ratio: 1 / 30,
            level: "ok",
          },
        ],
      }),
    });

    await healthPage.goto();

    await expect(healthPage.capacityLine("limits.cpu")).toContainText("25% of 40 cores");
    await expect(healthPage.capacityPeak("limits.cpu")).toHaveText("24h peak: 39.6 cores (99%)");
    await expect(healthPage.capacityPeak("pods")).toHaveText("24h peak: 31");
    await expect(healthPage.capacityPeak("requests.storage")).toHaveCount(0);
    await expect(healthPage.capacityWarning()).toContainText(
      "limits.cpu reached 99% of its quota in the last 24 hours. Pods starting then may have been refused.",
    );
  });

  test("the quota dialog offers every line and sends only what it shows", async ({ page }) => {
    await data.environmentHealth.interceptEnvironmentHealth();
    const sent = await data.resourceUsage.interceptUpdateResourceLimits();

    await healthPage.goto();
    await healthPage.openQuotaDialog();

    await expect(healthPage.quotaInput("requests.storage (GiB)")).toHaveValue("30");
    await expect(healthPage.quotaInput("pods")).toHaveValue("");
    await expect(healthPage.quotaInput("persistentvolumeclaims")).toHaveValue("60");
    await expect(healthPage.quotaInput("services")).toHaveValue("");
    await expect(healthPage.quotaInput("limits.memory (GiB)")).toHaveValue("52");

    await healthPage.quotaInput("pods").fill("2.5");
    await healthPage.saveButton().click();
    await expect(healthPage.dialog()).toContainText("Enter a whole number above 0");
    expect(sent).toEqual([]);

    await healthPage.quotaInput("pods").fill("60");
    await healthPage.quotaInput("requests.storage (GiB)").fill("50");
    await healthPage.quotaInput("services").fill("40");
    await healthPage.saveButton().click();

    await expect(healthPage.dialog()).toBeHidden();
    expect(sent).toEqual([
      {
        requests_storage_bytes: 50 * GIB,
        persistentvolumeclaims: 60,
        pods: 60,
        services: 40,
        limits_memory_bytes: 52 * GIB,
        limits_cpu_cores: 30,
        requests_memory_bytes: 20 * GIB,
        requests_cpu_cores: 5,
      },
    ]);
    await expect(page.getByText("Namespace quota saved")).toBeVisible();
  });

  test("is listed under Overview, which opens the existing overview", async ({ page }) => {
    await data.environmentHealth.interceptEnvironmentHealth();

    await page.goto("/dashboard/platform/event-deliveries");
    const overview = page
      .getByRole("navigation", { name: "Main" })
      .getByRole("link", { name: "Overview", exact: true });
    await expect(overview).toHaveAttribute("href", "/dashboard/platform");
    await expect(page.getByRole("complementary").getByRole("link").first()).toHaveText("Overview");

    await healthPage.goto();
    await expect(healthPage.heading()).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Overview/Health");
  });

  test("a failed load can be retried", async ({ page }) => {
    await data.environmentHealth.interceptEnvironmentHealth({ status: 500 });

    await healthPage.goto();

    await expect(page.getByText("We couldn't load environment health")).toBeVisible();
    await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
  });

  test.describe("on a phone", () => {
    test.use({ viewport: { width: 375, height: 812 } });

    test("fits the screen without scrolling sideways", async ({ page }) => {
      const base = mockEnvironmentHealth();
      await data.environmentHealth.interceptEnvironmentHealth({
        body: {
          ...base,
          volumes: {
            ...(base.volumes as Record<string, unknown>),
            // Agent volume names are long; the row must cut them short, not widen the page.
            usage: [
              volumeUsage({
                name: `agent-${ENV_ADA_ID}`,
                group: "active_agents",
                size: GIB,
                used: 0.8 * GIB,
                agent: true,
              }),
            ],
          },
        },
      });

      const overflow = () =>
        page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

      await healthPage.goto();
      await expect(healthPage.capacityLine("requests.storage")).toBeVisible();
      expect(await overflow()).toBe(0);

      await healthPage.goto("storage");
      await expect(healthPage.volumeUsage()).toBeVisible();
      expect(await overflow()).toBe(0);
    });
  });
});
