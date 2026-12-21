const http = require('http');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');


const PROXY_PORT = Number(process.env.LLM_PROXY_PORT || 8090);
const PORT = parseInt(process.env.HEALTHZ_PORT || '8081', 10);
// Test-only override; the builders never set it.
const CGROUP_ROOT = process.env.HEALTHZ_CGROUP_ROOT || '/sys/fs/cgroup';
// Where the Agent's volume claim is mounted (builders/openclaw.py). Test-only override too.
const DATA_DIR = process.env.HEALTHZ_DATA_DIR || '/home/node/.openclaw';
const SETUP_READY_FILE = process.env.AGENT_RUNTIME_SETUP_READY_FILE || '/tmp/agentbarn-runtime-setup-ready';
const CACHE_TTL_MS = 10_000;
const LITELLM_PROXY_TARGET = process.env.LITELLM_PROXY_TARGET || '';
const HEALTH_COMMAND = JSON.parse(process.env.HEALTHZ_HEALTH_COMMAND || '["openclaw", "health", "--json"]');
const BOT_SECRET_ROOT = process.env.BOT_SECRET_ROOT || '/run/agentbarn/bots';
const BOT_ACTIVE_FILE = process.env.BOT_ACTIVE_FILE || '/tmp/agentbarn-active-bots.json';
const MAIN_AGENT = 'main';
const DEFAULT_ACCOUNT = 'default';

let cache = null;
let proxyServer = null;
let refreshing = false;

const MODEL_UNAVAILABLE = 'MODEL_UNAVAILABLE';
const MODEL_BUSY = 'MODEL_BUSY';
const MODEL_CREDIT_EXHAUSTED = 'MODEL_CREDIT_EXHAUSTED';
const MODEL_NOTICES = {
  MODEL_KEY_REJECTED:
    "The model service rejected this agent's access key, so it cannot reply right now. " +
    "Ask your administrator to check the agent's model setup.",
  MODEL_ACCESS_DENIED:
    'The model service denied this agent access to its model, so it cannot reply right now. ' +
    'Ask your administrator to check which models the agent may use.',
  [MODEL_CREDIT_EXHAUSTED]:
    "The model provider's account has run out of credit. Ask a Platform Administrator to add credit.",
  MODEL_NOT_FOUND:
    "The model this agent uses isn't available, so it cannot reply right now. " +
    "Ask your administrator to check the agent's model setup.",
  [MODEL_UNAVAILABLE]:
    'The model service is not responding, so this agent could not reply. Try again in a few minutes.',
  [MODEL_BUSY]:
    'The model service is busy right now, so this agent could not reply. Try again in a few minutes.',
};
const RETRY_DELAYS_MS = { [MODEL_UNAVAILABLE]: [2_000, 5_000], [MODEL_BUSY]: [5_000, 10_000, 15_000] };
const SILENCE_MS = 120_000;
const ANSWER_WITHIN_MS = 280_000;
const SCHEDULED_RUN = /^\[cron:\S+ /m;
const TERMINAL_LLM_ERRORS = {
  401: 'LLM API key is invalid or expired. Check your API key configuration.',
  402: MODEL_NOTICES[MODEL_CREDIT_EXHAUSTED],
  403: 'LLM API access denied. Check your account permissions.',
};

// Neutral about whose limit ran out: the Agent's own and its Organization's come back
// as the same error type, and telling them apart would mean parsing upstream text.
const BUDGET_EXHAUSTED =
  'A model spend limit has been reached, so this agent cannot reply right now. ' +
  'Contact your administrator to raise it or wait for the limit to renew.';
// On credit (AGENTBARN_SPEND_LIMIT_KIND=credit) nothing sits beneath the Organization's
// balance, so running out means buying more, and the notice says who can.
const ON_CREDIT = process.env.AGENTBARN_SPEND_LIMIT_KIND === 'credit';
const CREDIT_EXHAUSTED =
  'This organization has used all its credit, so this agent cannot reply right now. ' +
  "Ask the organization's owner to add more credit.";
const SPENT_MESSAGE = ON_CREDIT ? CREDIT_EXHAUSTED : BUDGET_EXHAUSTED;
const SPENT_CODE = ON_CREDIT ? 'CREDIT_EXHAUSTED' : 'SPEND_LIMIT_REACHED';

// An exhausted limit has been seen as a 400, is documented as a 429, and is a 422 by
// default on LiteLLM releases after the pinned one, depending on which budget was hit
// and which proxy version answered. All are buffered and matched on the error body, so
// a version difference cannot leak the upstream text. These statuses also carry
// malformed requests, unknown models and rate limits, which must keep their own errors.
const BUDGET_STATUSES = [400, 422, 429];
// Terminal for both runtimes, like the credits-exhausted 402 above.
const BUDGET_EXHAUSTED_STATUS = 402;

// Where the Communications adapter in this container learns why a turn failed. The
// runtime does not carry the reason out reliably (OpenClaw replaces this proxy's
// message with its own billing text), so the refusal is recorded here and read there.
const LLM_ERROR_MARKER = process.env.AGENTBARN_LLM_ERROR_MARKER || '/tmp/agentbarn-llm-terminal-error.json';

const MODEL_FAILURE_CODES = { 401: 'MODEL_KEY_REJECTED', 403: 'MODEL_ACCESS_DENIED' };
const NOTICE_CODES = {
  ...MODEL_FAILURE_CODES,
  402: MODEL_CREDIT_EXHAUSTED,
  404: 'MODEL_NOT_FOUND',
  429: MODEL_BUSY,
};
const UPSTREAM_TIMEOUT = 408;
const NOTICE_MODEL = 'agentbarn-notice';
const givenReplies = new Map();

// Best effort: a failed write costs the person chatting a precise reason, never the
// response itself.
function llmErrorMarker(authorization) {
  if (!process.env.RUNTIME_SESSION_PREFIX) return LLM_ERROR_MARKER;
  const key = String(authorization || '').replace(/^Bearer\s+/i, '').trim();
  return `${LLM_ERROR_MARKER}.${crypto.createHash('sha256').update(key).digest('hex').slice(0, 16)}`;
}

function recordTerminalLlmError(code, authorization, reply = null) {
  const marker = llmErrorMarker(authorization);
  const at = Date.now() / 1000;
  const given = givenReplies.get(marker) ?? new Map();
  givenReplies.set(marker, given);
  if (reply !== null) given.set(reply, { code, text: reply, at });
  try {
    const tmp = `${marker}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify({ code, at, replies: [...given.values()] }));
    fs.renameSync(tmp, marker);
  } catch {
    // Ignored on purpose; see above.
  }
}
function modelFailureCode(path, status) {
  if (!String(path || '').split('?')[0].endsWith('/chat/completions')) return null;
  if (status == null || status >= 500 || status === UPSTREAM_TIMEOUT) return MODEL_UNAVAILABLE;
  return MODEL_FAILURE_CODES[status] || null;
}

function budgetMessage(body) {
  try {
    const { error } = JSON.parse(body.toString('utf8'));
    return error && error.type === 'budget_exceeded' ? SPENT_MESSAGE : null;
  } catch {
    return null;
  }
}

// Native chat posts whatever the runtime answers, and OpenClaw answers any 402 with its
// own "top up your API key" billing text. So a refused chat completion is answered as an
// ordinary assistant reply carrying the notice instead; the marker above keeps the
// notice, so the Web Chat adapter and Workflow steps still count the turn as failed.
// Requests the proxy cannot read back fall through to the 402.
const MAX_INSPECTED_REQUEST_BYTES = 8 * 1024 * 1024;

function noticeCode(path, status) {
  if (!path.split('?')[0].endsWith('/chat/completions')) return null;
  return modelFailureCode(path, status) || NOTICE_CODES[status] || null;
}

function isAnswerable(requestBody) {
  let request;
  try {
    request = JSON.parse(requestBody.toString('utf8'));
  } catch {
    return false;
  }
  if (!request?.tools?.length) return false;
  const text = (content) =>
    typeof content === 'string' ? content : (content || []).map((part) => part?.text || '').join('\n');
  return !(request.messages || []).some(
    (message) => message.role === 'user' && SCHEDULED_RUN.test(text(message.content)),
  );
}

function noticeCompletion(path, requestBody, notice) {
  if (!path.split('?')[0].endsWith('/chat/completions') || !requestBody) return null;
  let request;
  try {
    request = JSON.parse(requestBody.toString('utf8'));
  } catch {
    return null;
  }
  if (!request || typeof request !== 'object') return null;
  const id = `chatcmpl-${NOTICE_MODEL}-${Date.now()}`;
  const created = Math.floor(Date.now() / 1000);
  const model = NOTICE_MODEL;
  const usage = { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 };
  if (request.stream === true) {
    const chunk = (choice, extra = {}) =>
      `data: ${JSON.stringify({ id, object: 'chat.completion.chunk', created, model, choices: [choice], ...extra })}\n\n`;
    const body =
      chunk({ index: 0, delta: { role: 'assistant', content: notice }, finish_reason: null }) +
      chunk({ index: 0, delta: {}, finish_reason: 'stop' }, { usage }) +
      'data: [DONE]\n\n';
    return { contentType: 'text/event-stream; charset=utf-8', body };
  }
  const body = JSON.stringify({
    id,
    object: 'chat.completion',
    created,
    model,
    choices: [{ index: 0, message: { role: 'assistant', content: notice }, finish_reason: 'stop' }],
    usage,
  });
  return { contentType: 'application/json', body };
}

// Native channel Connections have no supervisor session, so their health
// transitions reach the Connection Journal from the gateway's own snapshot.
// Content-free: provider error text (lastError) never leaves the pod.
const NATIVE_CHANNELS = (process.env.AGENTBARN_NATIVE_CHANNELS || '').split(',').filter(Boolean);
const lastChannelStage = {};

function productPlatform(channelId) {
  return channelId === 'msteams' ? 'teams' : channelId;
}

// The Slack and Discord providers set connected: true once their socket is up,
// and Telegram after its first successful poll; until then a running channel is
// still connecting.
function channelStage(snapshot) {
  if (!snapshot) return null;
  if (snapshot.running) return snapshot.connected === true ? 'connection_connected' : 'connection_connecting';
  return snapshot.restartPending ? 'connection_degraded' : 'connection_error';
}

function identityFor(agent) {
  if (agent === MAIN_AGENT) return { agentId: process.env.AGENT_ID || '', key: process.env.INGEST_API_KEY || '' };
  try {
    const agentId = fs.readFileSync(path.join(BOT_SECRET_ROOT, agent, 'AGENT_ID'), 'utf8');
    const key = fs.readFileSync(path.join(BOT_SECRET_ROOT, agent, 'INGEST_API_KEY'), 'utf8');
    return agentId === agent && key ? { agentId, key } : null;
  } catch {
    return null;
  }
}

function accountSnapshots(platform, channel) {
  if (!channel) return [];
  if (!channel.accounts || typeof channel.accounts !== 'object') return [[MAIN_AGENT, channel]];
  return Object.entries(channel.accounts).map(([account, snapshot]) => [
    account === DEFAULT_ACCOUNT ? MAIN_AGENT : account,
    snapshot,
  ]);
}

function reportChannelHealth(channels) {
  const { AGENT_ID, INGEST_URL, INGEST_API_KEY } = process.env;
  if (!AGENT_ID || !INGEST_URL || !INGEST_API_KEY) return;
  const byAgent = new Map();
  for (const platform of NATIVE_CHANNELS) {
    for (const [agent, snapshot] of accountSnapshots(platform, channels[platform])) {
      const stage = channelStage(snapshot);
      const key = `${agent}:${platform}`;
      if (!stage || lastChannelStage[key] === stage) continue;
      lastChannelStage[key] = stage;
      if (!byAgent.has(agent)) byAgent.set(agent, []);
      byAgent.get(agent).push({
        stage,
        platform: productPlatform(platform),
        occurred_at: new Date().toISOString(),
        ...(stage === 'connection_error' ? { error_code: 'channel_stopped' } : {}),
      });
    }
  }
  for (const [agent, events] of byAgent) {
    const identity = identityFor(agent);
    if (identity) postChannelEvents(INGEST_URL, identity, events);
  }
}

function postChannelEvents(ingestUrl, identity, events) {
  const body = JSON.stringify({ events });
  const req = http.request(`${ingestUrl}/agents/${identity.agentId}/communication-events`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${identity.key}`,
      'Content-Length': Buffer.byteLength(body),
    },
    timeout: 10_000,
  });
  req.on('response', (res) => res.resume());
  // ponytail: best-effort, a dropped transition shows on the next change; retry if health gaps show up.
  req.on('error', (err) => console.error(`[healthz] channel health report failed: ${err.message}`));
  req.on('timeout', () => req.destroy(new Error('timeout')));
  req.end(body);
}

function refresh() {
  if (refreshing) return;
  refreshing = true;
  execFile(HEALTH_COMMAND[0], HEALTH_COMMAND.slice(1), { timeout: 15_000 }, (err, stdout) => {
    refreshing = false;
    if (err) {
      cache = { ok: false, everConnected: false, reason: err.message };
      return;
    }
    try {
      reportChannelHealth(JSON.parse(stdout).channels || {});
      cache = { ok: true, everConnected: true };
    } catch {
      cache = { ok: false, everConnected: false, reason: 'failed to parse health output' };
    }
  });
}

refresh();
setInterval(refresh, CACHE_TTL_MS);

function metricsText() {
  const ok = cache?.ok ? 1 : 0;
  const ever = (cache?.ok || cache?.everConnected) ? 1 : 0;
  const lines = [
    '# HELP agent_healthz_ok 1 if the agent runtime is reachable, 0 otherwise',
    '# TYPE agent_healthz_ok gauge',
    `agent_healthz_ok ${ok}`,
    '# HELP agent_healthz_ever_connected 1 once the runtime has connected at least once',
    '# TYPE agent_healthz_ever_connected gauge',
    `agent_healthz_ever_connected ${ever}`,
  ];
  return lines.join('\n') + '\n';
}

function parseUint(text) {
  const trimmed = text.trim();
  return /^\d+$/.test(trimmed) ? Number(trimmed) : null;
}

function readCgroup(name) {
  try {
    return fs.readFileSync(path.join(CGROUP_ROOT, name), 'utf8');
  } catch {
    return null;
  }
}

// A single-number cgroup file; `max` (no limit) and unreadable both give null.
function cgroupInt(name) {
  const text = readCgroup(name);
  return text === null ? null : parseUint(text);
}

// A flat `key value` cgroup file. Unknown and malformed lines are skipped.
function cgroupKeyed(name) {
  const values = new Map();
  for (const line of (readCgroup(name) || '').split('\n')) {
    const parts = line.trim().split(/\s+/);
    const value = parts.length === 2 ? parseUint(parts[1]) : null;
    if (value !== null) values.set(parts[0], value);
  }
  return values;
}

function cpuLimitCores() {
  const parts = (readCgroup('cpu.max') || '').trim().split(/\s+/);
  if (parts.length !== 2) return null;
  const quota = parseUint(parts[0]);
  const period = parseUint(parts[1]);
  return quota && period ? quota / period : null;
}

// Container CPU and memory from the cgroup v2 files. Every series is independent:
// one that cannot be read is left out, never guessed. The order and help text must
// match hermes/healthz-server.py (a test compares them).
function resourceMetricsText() {
  const current = cgroupInt('memory.current');
  const inactive = cgroupKeyed('memory.stat').get('inactive_file');
  const cpuStat = cgroupKeyed('cpu.stat');
  const usageUsec = cpuStat.get('usage_usec');
  const workingSet = current !== null && inactive !== undefined ? Math.max(current - inactive, 0) : null;
  const series = [
    [
      'agent_cgroup_metrics_available',
      'gauge',
      "1 if the container's cgroup v2 CPU and memory files were readable at this scrape, 0 otherwise",
      workingSet !== null && usageUsec !== undefined ? 1 : 0,
    ],
    [
      'agent_memory_working_set_bytes',
      'gauge',
      'Container memory in use excluding reclaimable page cache (memory.current minus inactive_file)',
      workingSet,
    ],
    ['agent_memory_limit_bytes', 'gauge', 'Container memory limit (memory.max); absent when unlimited', cgroupInt('memory.max')],
    [
      'agent_cpu_usage_seconds_total',
      'counter',
      'CPU time consumed by the container (cpu.stat usage_usec)',
      usageUsec === undefined ? null : usageUsec / 1e6,
    ],
    [
      'agent_cpu_limit_cores',
      'gauge',
      'Container CPU limit in cores (cpu.max quota / period); absent when unlimited',
      cpuLimitCores(),
    ],
    ['agent_cpu_periods_total', 'counter', 'CFS enforcement periods elapsed (cpu.stat nr_periods)', cpuStat.get('nr_periods') ?? null],
    [
      'agent_cpu_throttled_periods_total',
      'counter',
      'CFS periods in which the container was throttled (cpu.stat nr_throttled)',
      cpuStat.get('nr_throttled') ?? null,
    ],
  ];
  const lines = [];
  for (const [name, kind, help, value] of series) {
    if (value !== null) lines.push(`# HELP ${name} ${help}`, `# TYPE ${name} ${kind}`, `${name} ${value}`);
  }
  return lines.join('\n') + '\n';
}

// The data volume's size, use and free space as its file system reports them
// (statfs, as `df` does), never by walking files. Left out when the mount cannot be
// read. The order and help text must match hermes/healthz-server.py.
function volumeMetricsText() {
  let stats;
  try {
    stats = fs.statfsSync(DATA_DIR);
  } catch {
    return '';
  }
  const series = [
    ['agent_volume_size_bytes', "Size of the Agent's data volume as its file system reports it", stats.blocks],
    ['agent_volume_used_bytes', "Bytes in use on the Agent's data volume", stats.blocks - stats.bfree],
    ['agent_volume_available_bytes', 'Bytes the Agent can still write to its data volume', stats.bavail],
  ];
  const lines = [];
  for (const [name, help, blocks] of series) {
    lines.push(`# HELP ${name} ${help}`, `# TYPE ${name} gauge`, `${name} ${blocks * stats.bsize}`);
  }
  return lines.join('\n') + '\n';
}

function healthzResult() {
  if (!cache) return [503, { status: 'starting' }];
  if (cache.ok) return [200, { status: 'ok' }];
  if (cache.everConnected) return [500, { status: 'error', reason: cache.reason }];
  return [503, { status: 'starting', reason: cache.reason }];
}

function withServedBots(body) {
  try {
    return { ...body, served_bots: JSON.parse(fs.readFileSync(BOT_ACTIVE_FILE, 'utf8')).map((entry) => entry.id) };
  } catch {
    return body;
  }
}

function sendJson(res, code, body) {
  res.writeHead(code, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(body));
}

const server = http.createServer((req, res) => {
  if (req.method !== 'GET') { res.writeHead(404); res.end(); return; }

  if (req.url === '/ready') {
    const ready = fs.existsSync(SETUP_READY_FILE);
    sendJson(res, ready ? 200 : 503, { ready });
  } else if (req.url === '/metrics') {
    // Prometheus exposition content type; canonical value lives in
    // api/core/metrics.py (standalone script, cannot share the constant).
    res.writeHead(200, { 'Content-Type': 'text/plain; version=0.0.4; charset=utf-8' });
    res.end(metricsText() + resourceMetricsText() + volumeMetricsText());
  } else if (req.url === '/healthz') {
    const [code, body] = healthzResult();
    sendJson(res, code, withServedBots(body));
  } else {
    res.writeHead(404);
    res.end();
  }
});

process.on('SIGTERM', () => {
  if (proxyServer) proxyServer.close();
  server.close(() => process.exit(0));
});

server.listen(PORT, () => console.log('[healthz] listening on :' + PORT));

// ---------------------------------------------------------------------------
// LLM proxy — intercepts terminal errors and returns clean messages
// ---------------------------------------------------------------------------

if (LITELLM_PROXY_TARGET) {
  const targetUrl = new URL(LITELLM_PROXY_TARGET);
  const targetModule = targetUrl.protocol === 'https:' ? https : http;
  const targetPort = targetUrl.port || (targetUrl.protocol === 'https:' ? 443 : 80);

  proxyServer = http.createServer((clientReq, clientRes) => {
    // Kept so a refusal can be retried, or answered in the request's own format.
    const requestChunks = [];
    let requestBytes = 0;
    clientReq.on('data', (c) => {
      requestBytes += c.length;
      if (requestBytes <= MAX_INSPECTED_REQUEST_BYTES) requestChunks.push(c);
    });
    const requestBody = () =>
      requestBytes <= MAX_INSPECTED_REQUEST_BYTES ? Buffer.concat(requestChunks) : null;

    const opts = {
      hostname: targetUrl.hostname,
      port: targetPort,
      path: clientReq.url,
      method: clientReq.method,
      headers: { ...clientReq.headers, host: targetUrl.host },
      timeout: SILENCE_MS,
    };

    const whenRequestRead = (next) => {
      if (clientReq.complete) return next();
      clientReq.once('end', next);
      clientReq.resume();
    };

    const sendCompletion = (completion) => {
      clientRes.writeHead(200, {
        'Content-Type': completion.contentType,
        'Content-Length': Buffer.byteLength(completion.body),
      });
      clientRes.end(completion.body);
    };

    const startedAt = Date.now();
    let retryTimer = null;
    clientRes.on('close', () => clearTimeout(retryTimer));

    const retryOrAnswer = (code, attempt) => {
      if (clientRes.destroyed) return;
      const delay = RETRY_DELAYS_MS[code]?.[attempt];
      const inTime = Date.now() - startedAt + delay + SILENCE_MS <= ANSWER_WITHIN_MS;
      if (delay !== undefined && inTime) {
        retryTimer = setTimeout(() => callUpstream(attempt + 1).end(requestBody()), delay);
        return;
      }
      const notice = MODEL_NOTICES[code];
      recordTerminalLlmError(code, clientReq.headers.authorization, notice);
      sendCompletion(noticeCompletion(clientReq.url, requestBody(), notice));
    };

    const callUpstream = (attempt) => {
      let answering = false;
      let streaming = false;
      let failed = false;
      const fail = () => whenRequestRead(() => {
        if (failed) return;
        failed = true;
        if (!clientRes.headersSent && !clientRes.destroyed) {
          const failureCode = modelFailureCode(clientReq.url, null);
          if (failureCode) recordTerminalLlmError(failureCode, clientReq.headers.authorization);
          if (failureCode && isAnswerable(requestBody())) {
            retryOrAnswer(failureCode, attempt);
            return;
          }
          const body = JSON.stringify({
            error: { message: 'LLM proxy upstream unreachable', type: null, param: null, code: '502' }
          });
          clientRes.writeHead(502, {
            'Content-Type': 'application/json',
            'Content-Length': Buffer.byteLength(body),
          });
          clientRes.end(body);
        } else {
          clientRes.destroy();
        }
      });
      const upstreamReq = targetModule.request(opts, (upstreamRes) => {
        answering = true;
        upstreamRes.on('error', fail);
        const failureCode = modelFailureCode(clientReq.url, upstreamRes.statusCode);
        if (failureCode) recordTerminalLlmError(failureCode, clientReq.headers.authorization);
        const mapped = TERMINAL_LLM_ERRORS[upstreamRes.statusCode];
        // Only these are buffered alongside the mapped statuses. Everything else must
        // keep streaming, which collecting it here would break.
        const notice = noticeCode(clientReq.url, upstreamRes.statusCode);
        if (mapped || notice || BUDGET_STATUSES.includes(upstreamRes.statusCode)) {
          const chunks = [];
          upstreamRes.on('data', (c) => chunks.push(c));
          upstreamRes.on('end', () => whenRequestRead(() => {
            const raw = Buffer.concat(chunks);
            const budget = mapped ? null : budgetMessage(raw);
            if (notice && !budget && isAnswerable(requestBody())) {
              retryOrAnswer(notice, attempt);
              return;
            }
            const cleanMsg = mapped || budget;
            if (!cleanMsg) {
              // A 400 we have no better words for: pass it through untouched.
              clientRes.writeHead(upstreamRes.statusCode, upstreamRes.headers);
              clientRes.end(raw);
              return;
            }
            // A spent limit is answered as 402 whatever the proxy said: it usually says
            // 429, which the runtime retries as a rate limit indefinitely, so the person
            // chatting would never hear back at all.
            const status = budget ? BUDGET_EXHAUSTED_STATUS : upstreamRes.statusCode;
            if (budget) {
              const completion = noticeCompletion(clientReq.url, requestBody(), cleanMsg);
              recordTerminalLlmError(SPENT_CODE, clientReq.headers.authorization, completion ? cleanMsg : null);
              if (completion) {
                sendCompletion(completion);
                return;
              }
            }
            const body = JSON.stringify({
              error: { message: cleanMsg, type: null, param: null, code: String(status) }
            });
            clientRes.writeHead(status, {
              'Content-Type': 'application/json',
              'Content-Length': Buffer.byteLength(body),
            });
            clientRes.end(body);
          }));
        } else {
          streaming = true;
          clientRes.writeHead(upstreamRes.statusCode, upstreamRes.headers);
          upstreamRes.pipe(clientRes);
        }
      });

      upstreamReq.on('error', fail);
      upstreamReq.on('timeout', () => {
        if (streaming || !(answering || isAnswerable(requestBody()))) return;
        upstreamReq.destroy(new Error('model service silent'));
      });
      return upstreamReq;
    };

    const firstCall = callUpstream(0);
    clientReq.pipe(firstCall);
    clientReq.on('close', () => { if (!clientReq.complete) firstCall.destroy(); });
  });

  proxyServer.listen(PROXY_PORT, () => console.log('[llm-proxy] listening on :' + PROXY_PORT));
}
