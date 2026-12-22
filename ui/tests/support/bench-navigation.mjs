// Compares how fast two deployments of the web app feel, against the same API and data.
//
//   BENCH_HOSTS="next=https://a.example,tsr=https://b.example" \
//   BENCH_EMAIL_FILE=... BENCH_PASSWORD_FILE=... \
//   node tests/support/bench-navigation.mjs
//
// Optional: BENCH_RUNS (default 10), BENCH_CPU_THROTTLE (default 1, e.g. 4 for a slow
// laptop), BENCH_HOVER_MS (default 150: how long the pointer rests on a link before the
// click, as a person's does), BENCH_OUT (a JSON file for the raw samples), BENCH_RESOLVE
// ("host=ip,host=ip": addresses for the browser to use instead of looking the hosts up).
//
// Each run is a fresh browser context (empty cache), signed in through the login form.
// The hosts take turns, so drift in the API or the network lands on both.
import { readFileSync, writeFileSync } from "node:fs";

import { chromium } from "@playwright/test";

const hosts = (process.env.BENCH_HOSTS ?? "").split(",").filter(Boolean).map((entry) => {
  const [name, ...url] = entry.split("=");
  return { name, url: url.join("=").replace(/\/$/, "") };
});
if (hosts.length < 1) throw new Error("BENCH_HOSTS is required: name=url,name=url");
const email = readFileSync(process.env.BENCH_EMAIL_FILE, "utf8").trim();
const password = readFileSync(process.env.BENCH_PASSWORD_FILE, "utf8").trim();
const RUNS = Number(process.env.BENCH_RUNS ?? 10);
const CPU_THROTTLE = Number(process.env.BENCH_CPU_THROTTLE ?? 1);
const HOVER_MS = Number(process.env.BENCH_HOVER_MS ?? 150);
const QUIET_MS = 300;
const STEP_TIMEOUT_MS = 30_000;

/**
 * Runs in the page before its own scripts: counts requests in flight and notes the last
 * time the page did anything (a request starting or ending, or the DOM changing), so a
 * navigation can be timed to the moment the page went quiet.
 */
function instrument() {
  const state = { inFlight: 0, lastActivity: performance.now(), longTaskMs: 0 };
  window.__bench = state;
  const touch = () => {
    state.lastActivity = performance.now();
  };
  const originalFetch = window.fetch;
  window.fetch = (...args) => {
    state.inFlight += 1;
    touch();
    // Settled when the response starts: a stream stays open for as long as the page does.
    return originalFetch(...args).finally(() => {
      state.inFlight -= 1;
      touch();
    });
  };
  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function send(...args) {
    state.inFlight += 1;
    touch();
    this.addEventListener("loadend", () => {
      state.inFlight -= 1;
      touch();
    });
    return originalSend.apply(this, args);
  };
  const observe = () => {
    new MutationObserver(touch).observe(document.documentElement, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
    });
  };
  if (document.documentElement) observe();
  else document.addEventListener("readystatechange", observe, { once: true });
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) state.longTaskMs += entry.duration;
    }).observe({ type: "longtask", buffered: true });
  } catch {
    // Long tasks are a Chromium entry type; without them the column stays 0.
  }
}

/**
 * Resolves with the time of the page's last activity once it has been quiet for QUIET_MS.
 *
 * Quiet is counted in checks that ran on time. A check that ran late means the page was
 * busy in between, and one that sees no activity since `after` means the work being timed
 * has not started: neither counts, so a slow machine cannot end the wait early.
 */
function waitForQuiet(page, after = 0) {
  return page.evaluate(
    ({ quietMs, timeoutMs, after, tickMs }) =>
      new Promise((resolve) => {
        const started = performance.now();
        let previous = started;
        let quietSince = null;
        const check = () => {
          const { inFlight, lastActivity } = window.__bench;
          const now = performance.now();
          const onTime = now - previous < tickMs * 3;
          previous = now;
          const idle = inFlight <= 0 && lastActivity > after && now - lastActivity >= tickMs;
          if (!idle || !onTime) quietSince = null;
          else if (quietSince === null) quietSince = now;
          if (quietSince !== null && now - quietSince >= quietMs) resolve(lastActivity);
          else if (now - started > timeoutMs) resolve(null);
          else setTimeout(check, tickMs);
        };
        check();
      }),
    { quietMs: QUIET_MS, timeoutMs: STEP_TIMEOUT_MS, after, tickMs: 25 },
  );
}

/** Hovers, rests, clicks, and times the click to the address change and to quiet. */
async function clickAndMeasure(page, locator, traffic) {
  await locator.hover();
  await page.waitForTimeout(HOVER_MS);
  traffic.reset();
  const before = await page.evaluate(() => ({ href: location.href, longTaskMs: window.__bench.longTaskMs }));
  // Timed in the page: the clock starts when the click lands, not when it was sent.
  const clicked = page.evaluate(
    (fromHref) =>
      new Promise((resolve) => {
        document.addEventListener(
          "click",
          () => {
            const start = performance.now();
            const poll = () => {
              if (location.href !== fromHref) resolve({ start, urlChanged: performance.now() });
              else if (performance.now() - start > 30_000) resolve({ start, urlChanged: null });
              else requestAnimationFrame(poll);
            };
            poll();
          },
          { capture: true, once: true },
        );
      }),
    before.href,
  );
  await locator.click();
  const { start, urlChanged } = await clicked;
  const quietAt = await waitForQuiet(page, start);
  const longTaskMs = await page.evaluate(() => window.__bench.longTaskMs);
  return {
    urlMs: urlChanged === null ? null : urlChanged - start,
    quietMs: quietAt === null ? null : quietAt - start,
    longTaskMs: longTaskMs - before.longTaskMs,
    requests: traffic.requests,
    kiloBytes: traffic.bytes / 1024,
  };
}

function trackTraffic(page) {
  const traffic = {
    requests: 0,
    bytes: 0,
    reset() {
      this.requests = 0;
      this.bytes = 0;
    },
  };
  page.on("requestfinished", async (request) => {
    traffic.requests += 1;
    const sizes = await request.sizes().catch(() => null);
    if (sizes) traffic.bytes += sizes.responseBodySize + sizes.responseHeadersSize;
  });
  return traffic;
}

async function runOnce(browser, host) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await context.addInitScript(instrument);
  const page = await context.newPage();
  if (CPU_THROTTLE > 1) {
    const session = await context.newCDPSession(page);
    await session.send("Emulation.setCPUThrottlingRate", { rate: CPU_THROTTLE });
  }
  const traffic = trackTraffic(page);
  const samples = {};

  // Signing in is not timed: it is the API's work.
  await page.goto(`${host.url}/login`);
  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[name="password"]').fill(password);
  await page.getByRole("button", { name: /log in/i }).click();
  await page.waitForURL(/\/dashboard\/[^/]+$/, { timeout: STEP_TIMEOUT_MS });
  await waitForQuiet(page);
  const home = new URL(page.url()).pathname;

  // A full page load of the dashboard, with the files already cached by the login page
  // load where the two share them: what a reload or a followed link costs.
  traffic.reset();
  const loadStart = Date.now();
  await page.goto(`${host.url}${home}`, { waitUntil: "commit" });
  const quietAt = await waitForQuiet(page);
  const paint = await page.evaluate(
    () => performance.getEntriesByName("first-contentful-paint")[0]?.startTime ?? null,
  );
  samples["load: dashboard"] = {
    urlMs: paint,
    quietMs: quietAt,
    longTaskMs: await page.evaluate(() => window.__bench.longTaskMs),
    requests: traffic.requests,
    kiloBytes: traffic.bytes / 1024,
    wallMs: Date.now() - loadStart,
  };

  const rail = (suffix) => page.locator(`a[href="${home}${suffix}"]`).first();
  const steps = [
    ["team → usage", () => rail("/agents")],
    ["usage → workflows", () => rail("/workflows")],
    ["workflows → settings", () => rail("/settings")],
    ["settings → team", () => rail("")],
    ["team → agent", () => page.locator(`a[href^="${home}/agents/"]`).first()],
    ["agent → chat", () => page.locator('a[href*="tab=chat"]').first()],
    ["chat → agent overview", () => page.locator(`a[href^="${home}/agents/"]:not([href*="?"])`).first()],
    ["agent → team", () => rail("")],
  ];
  for (const [name, find] of steps) {
    const locator = find();
    if (!(await locator.isVisible().catch(() => false))) {
      samples[name] = null;
      continue;
    }
    samples[name] = await clickAndMeasure(page, locator, traffic);
  }
  await context.close();
  return samples;
}

function summarize(values) {
  const sorted = values.filter((value) => typeof value === "number").sort((a, b) => a - b);
  if (sorted.length === 0) return { median: null, p95: null };
  const at = (q) => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))];
  return { median: at(0.5), p95: at(0.95) };
}

const resolve = (process.env.BENCH_RESOLVE ?? "").split(",").filter(Boolean).map((entry) => `MAP ${entry.replace("=", " ")}`);
const browser = await chromium.launch({
  args: resolve.length > 0 ? [`--host-resolver-rules=${resolve.join(", ")}`] : [],
});
const raw = Object.fromEntries(hosts.map((host) => [host.name, []]));
// A run that fails (a page that never loads) is tried again, up to twice RUNS rounds.
for (let round = 0; round < RUNS * 2; round += 1) {
  const short = hosts.filter((host) => raw[host.name].length < RUNS);
  if (short.length === 0) break;
  // Alternate who goes first.
  const order = round % 2 === 0 ? short : [...short].reverse();
  for (const host of order) {
    const label = `round ${round + 1} ${host.name} (${raw[host.name].length + 1}/${RUNS})`;
    try {
      raw[host.name].push(await runOnce(browser, host));
      process.stderr.write(`${label} ok\n`);
    } catch (error) {
      process.stderr.write(`${label} failed: ${error.message.split("\n")[0]}\n`);
    }
  }
}
await browser.close();

const summary = {};
for (const host of hosts) {
  const runs = raw[host.name];
  const steps = [...new Set(runs.flatMap((run) => Object.keys(run)))];
  summary[host.name] = Object.fromEntries(
    steps.map((step) => {
      const samples = runs.map((run) => run[step]).filter(Boolean);
      const metric = (key) => summarize(samples.map((sample) => sample[key]));
      return [
        step,
        {
          samples: samples.length,
          urlMs: metric("urlMs"),
          quietMs: metric("quietMs"),
          longTaskMs: metric("longTaskMs"),
          requests: metric("requests"),
          kiloBytes: metric("kiloBytes"),
        },
      ];
    }),
  );
}
const result = { runs: RUNS, cpuThrottle: CPU_THROTTLE, hoverMs: HOVER_MS, summary, raw };
if (process.env.BENCH_OUT) writeFileSync(process.env.BENCH_OUT, JSON.stringify(result, null, 2));

const round = (value) => (value === null ? "—" : Math.round(value));
for (const [name, steps] of Object.entries(summary)) {
  console.log(`\n${name}`);
  console.log("step".padEnd(26), "n".padStart(3), "url p50".padStart(8), "quiet p50".padStart(10), "quiet p95".padStart(10), "long p50".padStart(9), "reqs".padStart(5), "kB".padStart(7));
  for (const [step, m] of Object.entries(steps)) {
    console.log(
      step.padEnd(26),
      String(m.samples).padStart(3),
      String(round(m.urlMs.median)).padStart(8),
      String(round(m.quietMs.median)).padStart(10),
      String(round(m.quietMs.p95)).padStart(10),
      String(round(m.longTaskMs.median)).padStart(9),
      String(round(m.requests.median)).padStart(5),
      String(round(m.kiloBytes.median)).padStart(7),
    );
  }
}
