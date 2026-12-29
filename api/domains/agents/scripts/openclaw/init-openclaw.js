const fs = require('fs');
const path = require('path');

const HOME = process.env.HOME || '/home/node';
const TEMPLATE_DIR = '/app/config';
const WORKSPACE_DIR = path.join(HOME, '.openclaw', 'workspace');
const OVERLAY_PATH = path.join(TEMPLATE_DIR, 'openclaw-config-overlay.json');
const CONFIG_PATH = path.join(HOME, '.openclaw', 'openclaw.json');

// These paths are replaced wholesale from the overlay rather than deep-merged,
// so an old provider configuration cannot survive the headless-runtime cutover.
const REPLACE_PATHS = [
  ['channels'],
  ['bindings'],
  ['agents', 'defaults', 'heartbeat'],
  ['agents', 'entries'],
  ['plugins', 'entries', 'hindsight-openclaw'],
  ['plugins', 'entries', 'agentbarn-slack-access'],
  ['plugins', 'entries', 'agentbarn-approvals'],
  // Agent Barn owns the MCP server list: a server the Organization removed must go.
  ['mcp', 'servers'],
];

const BOT_ONLY_PATHS = [
  ['agents', 'ownership'],
  ['agents', 'defaults', 'systemAgent'],
  ['agents', 'entries'],
  ['plugins', 'entries', 'agentbarn-bot-env'],
  ['tools', 'agentToAgent'],
];
const BOT_KEYED = [
  { parts: ['models', 'providers'], pattern: /^litellm-bot-\d+$/ },
  { parts: ['secrets', 'providers'], pattern: /^bot\d+$/ },
];

const STATE_DB_PATH = path.join(HOME, '.openclaw', 'state', 'openclaw.sqlite');
const PAUSED_JOBS_PATH = path.join(HOME, '.openclaw', 'agentbarn-approvals', 'paused-jobs.json');
const UNCHECKED_KINDS = new Set(['stream', 'on-exit', 'command']);
const PLUGIN_SWITCHES = ['enabled', 'deny'];

function getPath(obj, parts) {
  return parts.reduce((cur, key) => (cur && typeof cur === 'object' ? cur[key] : undefined), obj);
}

function setPath(obj, parts, value) {
  const last = parts[parts.length - 1];
  const parent = parts.slice(0, -1).reduce((cur, key) => {
    if (!cur[key] || typeof cur[key] !== 'object') cur[key] = {};
    return cur[key];
  }, obj);
  parent[last] = value;
}

function deepMerge(base, overlay) {
  const result = Object.assign({}, base);
  for (const [key, val] of Object.entries(overlay)) {
    result[key] = (val && typeof val === 'object' && !Array.isArray(val)
      && result[key] && typeof result[key] === 'object' && !Array.isArray(result[key]))
      ? deepMerge(result[key], val)
      : val;
  }
  return result;
}

function isPathInside(child, parent) {
  const relative = path.relative(parent, child);
  return relative === '' || (!!relative && !relative.startsWith('..') && !path.isAbsolute(relative));
}

function pauseUncheckedJobs(modes) {
  if (!fs.existsSync(STATE_DB_PATH)) return;
  const { DatabaseSync } = require('node:sqlite');
  const db = new DatabaseSync(STATE_DB_PATH);
  try {
    if (!db.prepare("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cron_jobs'").get()) return;
    const jobs = db.prepare('SELECT store_key, job_id, job_json FROM cron_jobs').all()
      .map(row => ({ row, job: JSON.parse(row.job_json) }))
      .filter(({ job }) => job.enabled !== false && modes[job.agentId || 'main'] !== 'off'
        && (UNCHECKED_KINDS.has(job.schedule?.kind) || UNCHECKED_KINDS.has(job.payload?.kind)));
    if (jobs.length === 0) return;
    let paused = [];
    try { paused = JSON.parse(fs.readFileSync(PAUSED_JOBS_PATH, 'utf8')); } catch {}
    fs.mkdirSync(path.dirname(PAUSED_JOBS_PATH), { recursive: true });
    fs.writeFileSync(PAUSED_JOBS_PATH, JSON.stringify([...new Set([...paused, ...jobs.map(({ row }) => row.job_id)])]));
    const update = db.prepare('UPDATE cron_jobs SET enabled = 0, job_json = ? WHERE store_key = ? AND job_id = ?');
    for (const { row, job } of jobs) update.run(JSON.stringify({ ...job, enabled: false }), row.store_key, row.job_id);
    console.log(`[init-openclaw] Paused ${jobs.length} scheduled jobs that skip command approval`);
  } finally {
    db.close();
  }
}

// Files the agent writes runtime state to — never overwrite on restart.
const AGENT_OWNED_FILES = new Set(['USER.md']);

fs.mkdirSync(WORKSPACE_DIR, { recursive: true });
for (const file of fs.readdirSync(TEMPLATE_DIR)) {
  if (!file.endsWith('.md')) continue;
  const dest = path.join(WORKSPACE_DIR, file);
  if (AGENT_OWNED_FILES.has(file) && fs.existsSync(dest)) {
    console.log(`[init-openclaw] Preserving workspace/${file} (agent-owned)`);
    continue;
  }
  fs.copyFileSync(path.join(TEMPLATE_DIR, file), dest);
  console.log(`[init-openclaw] Copied workspace/${file}`);
}

// Reconstruct skill docs under workspace/skills/<path> from the bundled manifest.
const SKILLS_MANIFEST = path.join(TEMPLATE_DIR, 'skills.json');
if (fs.existsSync(SKILLS_MANIFEST)) {
  const SKILLS_DIR = path.join(WORKSPACE_DIR, 'skills');
  let entries = [];
  try { entries = JSON.parse(fs.readFileSync(SKILLS_MANIFEST, 'utf8')); }
  catch { entries = []; }
  let written = 0;
  for (const { path: rel, content } of entries) {
    const dest = path.join(SKILLS_DIR, rel);
    if (!isPathInside(dest, SKILLS_DIR)) continue;  // block ../ traversal
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.writeFileSync(dest, content);
    written += 1;
  }
  console.log(`[init-openclaw] Wrote ${written} skill files`);
}

let overlay;
try { overlay = JSON.parse(fs.readFileSync(OVERLAY_PATH, 'utf8')); }
catch { console.log('[init-openclaw] No overlay found, skipping'); process.exit(0); }

let config = {};
try { config = JSON.parse(fs.readFileSync(CONFIG_PATH, 'utf8')); } catch {}

// PRUNE DEPRECATED FIELDS FROM OLD CONFIG
if (config.tools && config.tools.exec) {
  delete config.tools.exec;
}
// Bridge retirement briefly denied the native message tool; preserve all other restrictions.
if (Array.isArray(config.tools?.deny)) {
  config.tools.deny = config.tools.deny.filter(tool => tool !== 'message');
}
// OpenClaw 2026.8 rejects these at startup; deep-merge would otherwise keep them.
if (config.agents && config.agents.defaults) delete config.agents.defaults.memorySearch;
if (config.memory) delete config.memory.backend;
if (config.meta) delete config.meta.lastTouchedAt;

const merged = deepMerge(config, overlay);

// Deep merging must not resurrect the retired managed messaging plugin on a PVC.
const plugins = merged.plugins;
if (plugins) {
  for (const key of ['entries', 'installs']) {
    if (plugins[key]) delete plugins[key]['agentbarn-messaging'];
  }
  for (const key of ['allow', 'deny']) {
    if (Array.isArray(plugins[key])) plugins[key] = plugins[key].filter(id => id !== 'agentbarn-messaging');
  }
  if (Array.isArray(plugins.load?.paths)) {
    plugins.load.paths = plugins.load.paths.filter(p => path.basename(p.replace(/\/$/, '')) !== 'agentbarn-messaging');
  }
}

for (const parts of REPLACE_PATHS) {
  const overlayVal = getPath(overlay, parts);
  if (overlayVal !== undefined) setPath(merged, parts, overlayVal);
}

for (const key of PLUGIN_SWITCHES) {
  if (merged.plugins && overlay.plugins && !(key in overlay.plugins)) delete merged.plugins[key];
}

const approvalModes = getPath(overlay, ['plugins', 'entries', 'agentbarn-approvals', 'config', 'modes']) || {};
if (Object.values(approvalModes).some(mode => mode !== 'off')) {
  setPath(merged, ['hooks', 'internal'], getPath(overlay, ['hooks', 'internal']));
  try { pauseUncheckedJobs(approvalModes); }
  catch (error) { console.log(`[init-openclaw] Could not pause scheduled jobs before start: ${error}`); }
}

for (const parts of BOT_ONLY_PATHS) {
  if (getPath(overlay, parts) !== undefined) continue;
  const parent = getPath(merged, parts.slice(0, -1));
  if (parent && typeof parent === 'object') delete parent[parts[parts.length - 1]];
}
for (const { parts, pattern } of BOT_KEYED) {
  const current = getPath(merged, parts);
  if (!current || typeof current !== 'object') continue;
  const wanted = getPath(overlay, parts) || {};
  for (const key of Object.keys(current)) {
    if (pattern.test(key) && !(key in wanted)) delete current[key];
  }
}
if (merged.secrets && merged.secrets.providers && Object.keys(merged.secrets.providers).length === 0) {
  delete merged.secrets.providers;
  if (Object.keys(merged.secrets).length === 0) delete merged.secrets;
}

fs.mkdirSync(path.dirname(CONFIG_PATH), { recursive: true });
fs.writeFileSync(CONFIG_PATH, JSON.stringify(merged, null, 2));
console.log('[init-openclaw] Config merged successfully');
