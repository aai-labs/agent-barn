#!/bin/sh
set -e

check() {
    printf 'checking %s ... ' "$1"
    shift
    if ! "$@" >/dev/null 2>&1; then
        echo FAILED
        exit 1
    fi
    echo ok
}

check python3   python3 --version
check hermes    hermes --version
check aai-cli   aai-cli --help
check gog       gog --version
check jq        jq --version
check rg        rg --version
check fd        fd --version
check tini      tini -h
check ffmpeg    ffmpeg -version
check convert   convert --version
check pdftotext pdftotext -v
check sqlite3   sqlite3 --version

# Agent Barn relies on scheduled Hermes runs receiving the same durable
# MEMORY.md / USER.md stores as interactive runs. This was disabled upstream
# before v2026.8.19, so pin the runtime contract in the image smoke test rather
# than discovering a regression from a live agent's output.
check cron-memory-contract python3 -c "
import ast
import inspect

from cron import scheduler


def fail(message):
    raise SystemExit('cron memory contract broken: ' + message)


tree = ast.parse(inspect.getsource(scheduler.run_job))
agent_calls = [
    node
    for node in ast.walk(tree)
    if isinstance(node, ast.Call)
    and (
        (isinstance(node.func, ast.Name) and node.func.id == 'AIAgent')
        or (isinstance(node.func, ast.Attribute) and node.func.attr == 'AIAgent')
    )
]
if len(agent_calls) != 1:
    fail(f'expected one AIAgent construction in run_job, found {len(agent_calls)}')

skip_memory = next(
    (keyword.value for keyword in agent_calls[0].keywords if keyword.arg == 'skip_memory'),
    None,
)
if not isinstance(skip_memory, ast.Constant) or skip_memory.value is not False:
    fail('run_job no longer constructs its AIAgent with skip_memory=False')

disabled = scheduler._resolve_cron_disabled_toolsets({})
if 'memory' in disabled:
    fail('cron disabled toolsets still contain memory')

if not scheduler._is_cron_silence_response('[SILENT]'):
    fail('[SILENT] no longer suppresses cron delivery')
if scheduler._is_cron_silence_response('Nothing to flag today.'):
    fail('ordinary prose is incorrectly treated as cron silence')
"

check memory-prompt-contract python3 -c "
import os
import tempfile
from pathlib import Path


with tempfile.TemporaryDirectory() as temp_home:
    os.environ['HERMES_HOME'] = temp_home

    from tools.memory_tool import MemoryStore

    memories = Path(temp_home) / 'memories'
    memories.mkdir()
    memories.joinpath('MEMORY.md').write_text('scheduled-memory-sentinel', encoding='utf-8')
    memories.joinpath('USER.md').write_text('scheduled-user-sentinel', encoding='utf-8')

    store = MemoryStore(memory_enabled=True, user_profile_enabled=True)
    store.load_from_disk()
    memory_prompt = store.format_for_system_prompt('memory') or ''
    user_prompt = store.format_for_system_prompt('user') or ''

    if 'scheduled-memory-sentinel' not in memory_prompt:
        raise SystemExit('MEMORY.md content was not rendered into the system prompt')
    if 'scheduled-user-sentinel' not in user_prompt:
        raise SystemExit('USER.md content was not rendered into the system prompt')
"

check workspace-write-safety-contract python3 -c "
import os

from agent.file_safety import get_safe_write_roots, get_write_denied_error

required = {os.path.realpath('/opt/data'), os.path.realpath('/workspace')}
roots = get_safe_write_roots()
if not required <= roots:
    raise SystemExit(f'write roots missing {sorted(required - roots)}: {sorted(roots)}')

for path in ('/workspace/memory/2026-09-17.md', '/workspace/local/scan_prs.py', '/opt/data/memories/USER.md'):
    if error := get_write_denied_error(path):
        raise SystemExit(error)

for path in ('/etc/passwd', '/etc/cron.d/agentbarn', '/app/config/start.sh'):
    if not get_write_denied_error(path):
        raise SystemExit(f'write to {path} is no longer denied')
"

check cron-session-id-contract python3 -c "
import ast
import inspect

from cron import scheduler

tree = ast.parse(inspect.getsource(scheduler.run_job))
prefixes = [
    node.values[0].value
    for node in ast.walk(tree)
    if isinstance(node, ast.JoinedStr)
    and node.values
    and isinstance(node.values[0], ast.Constant)
    and node.values[0].value.startswith('cron_')
]
if 'cron_' not in prefixes:
    raise SystemExit('run_job no longer builds its session id with the cron_ prefix')
"

# patch-cron-toolsets.py: a job's own enabled_toolsets is joined with the compulsory ones.
check cron-compulsory-toolset-contract python3 -c "
from cron import scheduler

compulsory = {'agentbarn', 'skills', 'memory', 'terminal'}
narrowed = scheduler._resolve_cron_enabled_toolsets({'enabled_toolsets': ['web', 'file']}, {})
if not ({'web', 'file'} | compulsory) <= set(narrowed or []):
    raise SystemExit(f'a job with its own toolsets lacks the compulsory ones: {narrowed}')
if 'browser' in narrowed:
    raise SystemExit(f'a job with its own toolsets is no longer limited to them: {narrowed}')
if compulsory & set(scheduler._resolve_cron_disabled_toolsets({})):
    raise SystemExit('cron policy disables a compulsory toolset')
"

# Browser (docs/features/agent-browser.md): Hermes's built-in browser_* tools, run through
# the agent-browser CLI on the headless shell linked at /opt/agentbarn. The API relies on the
# behaviour below; a Hermes upgrade that changes any of it must fail here, on the version
# bump, not on a live Agent. hermes_browser_driver.py (test-image.sh) drives a real page.
check agent-browser agent-browser --version
check chrome-headless-shell /opt/agentbarn/chrome-headless-shell --version
check chrome-hidden-by-default sh -c '[ -z "$PLAYWRIGHT_BROWSERS_PATH" ] && ! command -v chrome-headless-shell'
check browser-contract python3 -c "
import os
import subprocess

from tools import browser_tool as bt


def fail(message):
    raise SystemExit('browser contract broken: ' + message)


# The image's agent-browser is the version Hermes's tool is written against.
spec = bt.AGENT_BROWSER_NPX_SPEC
if not spec.startswith('agent-browser@^0.'):
    fail(f'unexpected agent-browser spec {spec!r}')
minor = spec.removeprefix('agent-browser@^').split('.')[:2]
installed = subprocess.run(['agent-browser', '--version'], capture_output=True, text=True, check=True).stdout.split()[-1]
if installed.split('.')[:2] != minor:
    fail(f'agent-browser {installed} is outside Hermes range {spec}')
# A browser is found only through AGENT_BROWSER_EXECUTABLE_PATH.
if bt._chromium_installed():
    fail('a browser is visible without AGENT_BROWSER_EXECUTABLE_PATH')
bt._cached_chromium_installed = None
os.environ['AGENT_BROWSER_EXECUTABLE_PATH'] = '/opt/agentbarn/chrome-headless-shell'
if not bt._chromium_installed():
    fail('AGENT_BROWSER_EXECUTABLE_PATH is no longer honoured')
"

# Runtime-owned Teams keeps Azure pointed at Agent Barn, which relays the authenticated
# activity to this private listener. Pin the adapter/route contract so a Hermes
# upgrade cannot leave the relay targeting a port or path the runtime no longer owns.
check teams-webhook-contract python3 -c "
import inspect
import sys

sys.path.insert(0, '/opt/hermes')
from gateway.config import Platform
from plugins.platforms.teams import adapter

if Platform('teams').value != 'teams':
    raise SystemExit('Teams is no longer a Hermes gateway platform')
source = inspect.getsource(adapter)
for marker in ('TEAMS_CLIENT_ID', 'TEAMS_CLIENT_SECRET', 'TEAMS_TENANT_ID', 'TEAMS_PORT', '/api/messages'):
    if marker not in source:
        raise SystemExit('Teams webhook contract no longer contains ' + marker)
"

# The telemetry-push plugin resolves a reply's chat through the gateway's
# session store. A Hermes upgrade that drops one of these has to fail here,
# on the version bump, rather than silently mis-filing conversations.
check telemetry-contract python3 -c "
import sys
sys.path.insert(0, '/opt/hermes')
from gateway.session import SessionEntry, SessionSource, SessionStore
from hermes_cli.hooks import _DEFAULT_PAYLOADS
from hermes_cli.plugins import VALID_HOOKS


def fail(message):
    raise SystemExit('telemetry-push contract broken: ' + message)


def kwarg_at_call_site(path, hook, kwarg):
    source = open(path).read()
    start = source.find('\\\"' + hook + '\\\",')
    if start == -1:
        fail(hook + ' is no longer invoked in ' + path)
    if kwarg not in source[start:start + 500]:
        fail(hook + ' no longer receives ' + kwarg)


hooks = {'pre_gateway_dispatch', 'post_llm_call', 'pre_tool_call', 'post_tool_call', 'on_session_end'}
if not hooks <= VALID_HOOKS:
    fail('missing hooks ' + str(hooks - VALID_HOOKS))

# The kwargs the chat-resolution path depends on, asserted at the real call
# sites rather than against hooks-test fixtures: pre_gateway_dispatch has no
# _DEFAULT_PAYLOADS entry, and a fixture could drift from the gateway anyway.
kwarg_at_call_site('/opt/hermes/gateway/run.py', 'pre_gateway_dispatch', 'session_store=')
kwarg_at_call_site('/opt/hermes/agent/turn_finalizer.py', 'post_llm_call', 'session_id=')

for hook in ('pre_tool_call', 'post_tool_call'):
    if 'tool_call_id' not in _DEFAULT_PAYLOADS[hook]:
        fail(hook + ' no longer carries tool_call_id')
if 'session_id' not in _DEFAULT_PAYLOADS['post_llm_call']:
    fail('post_llm_call no longer carries session_id')

if not hasattr(SessionStore, 'list_sessions'):
    fail('SessionStore.list_sessions is gone')
# Exactly what _resolve_chat reads off an entry, and off entry.origin.
if not {'session_id', 'chat_type', 'origin'} <= set(SessionEntry.__dataclass_fields__):
    fail('SessionEntry no longer exposes session_id/chat_type/origin')
if not {'chat_id', 'thread_id'} <= set(SessionSource.__dataclass_fields__):
    fail('SessionSource no longer exposes chat_id/thread_id')
"

check approvals-contract python3 -c "
import inspect
import sys

sys.path.insert(0, '/opt/hermes')


def fail(message):
    raise SystemExit('approvals contract broken: ' + message)


from hermes_cli.config_defaults import DEFAULT_CONFIG

approvals = DEFAULT_CONFIG.get('approvals') or {}
for key in ('mode', 'timeout', 'cron_mode', 'single_query_mode'):
    if key not in approvals:
        fail('approvals.' + key + ' is no longer a recognised config key')

if 'command_allowlist' not in DEFAULT_CONFIG:
    fail('command_allowlist is no longer a root-level config key')

from tools import approval

for name in ('load_permanent_allowlist', 'save_permanent_allowlist'):
    if not hasattr(approval, name):
        fail(name + ' is gone')
    if 'command_allowlist' not in inspect.getsource(getattr(approval, name)):
        fail(name + ' no longer reads/writes command_allowlist')

from gateway.platforms.api_server import _approval_event_choices

if _approval_event_choices(smart_denied=True, allow_permanent=True) != ['once', 'deny']:
    fail('smart-denied choice set changed')
if _approval_event_choices(smart_denied=False, allow_permanent=False) != ['once', 'session', 'deny']:
    fail('non-permanent choice set changed')
if _approval_event_choices(smart_denied=False, allow_permanent=True) != ['once', 'session', 'always', 'deny']:
    fail('default choice set changed')

source = open('/opt/hermes/gateway/platforms/api_server.py').read()
for marker in ('\"event\": \"approval.request\"', '\"run_id\": run_id', '\"choices\": _approval_event_choices('):
    if marker not in source:
        fail('approval.request no longer carries ' + marker)

for code in ('invalid_approval_choice', 'run_not_found', 'approval_not_active'):
    if code not in source:
        fail('approval endpoint no longer returns ' + code)
"

check approvals-allowlist-loads-at-import python3 -c "
import os
import sys
import tempfile

home = tempfile.mkdtemp()
os.environ['HERMES_HOME'] = home
with open(os.path.join(home, 'config.yaml'), 'w') as handle:
    handle.write('command_allowlist:\n- recursive delete\n')
sys.path.insert(0, '/opt/hermes')

from tools import approval

if 'recursive delete' not in approval._permanent_approved:
    raise SystemExit('approvals contract broken: command_allowlist is no longer loaded when tools.approval is imported')
"

# WhatsApp pairing and the adapter must start the baked-in bridge, not mirror it to the
# PVC and npm install there: that needs registry egress from the Agent pod.
check whatsapp-bridge-ready-without-npm python3 -c "
import sys
sys.path.insert(0, '/opt/hermes')

from gateway.platforms.whatsapp_common import resolve_whatsapp_bridge_dir
from plugins.platforms.whatsapp.adapter import _file_content_hash

bridge = resolve_whatsapp_bridge_dir()
if str(bridge) != '/opt/hermes/scripts/whatsapp-bridge':
    raise SystemExit(f'WhatsApp bridge would run from {bridge}, not the image')
stamp = bridge / 'node_modules' / '.hermes-pkg-hash'
if not stamp.exists() or stamp.read_text().strip() != _file_content_hash(bridge / 'package.json'):
    raise SystemExit('WhatsApp bridge dependencies are missing or stale; the adapter would npm install at start')
"
check whatsapp-bridge-loads node -e "import('/opt/hermes/scripts/whatsapp-bridge/node_modules/@whiskeysockets/baileys/lib/index.js')"
# Pairing waits for its credential writes before exiting, so a linked phone is not lost.
check whatsapp-pairing-flushes-session grep -q 'authSettled().finally' /opt/hermes/scripts/whatsapp-bridge/bridge.js
check whatsapp-pairing-tracks-key-writes grep -q 'state.keys.set = (data) => trackAuthWrite' /opt/hermes/scripts/whatsapp-bridge/bridge.js
check whatsapp-bridge-parses node --check /opt/hermes/scripts/whatsapp-bridge/bridge.js
# The chat socket, not only the bridge's fetch calls, must follow the pod's egress proxy.
check whatsapp-chat-uses-the-egress-proxy node -e "
const { spawn } = require('child_process');
const { mkdtempSync } = require('fs');
const server = require('http').createServer();
server.on('connect', (request, socket) => {
  socket.end('HTTP/1.1 502 Bad Gateway\r\n\r\n');
  if (request.url === 'web.whatsapp.com:443') finish(0);
});
let bridge;
function finish(code) { bridge.kill('SIGKILL'); process.exit(code); }
server.listen(0, '127.0.0.1', () => {
  const proxy = 'http://127.0.0.1:' + server.address().port;
  bridge = spawn('node', ['/opt/hermes/scripts/whatsapp-bridge/bridge.js', '--session', mkdtempSync('/tmp/wa-')], {
    env: { ...process.env, HTTPS_PROXY: proxy, HTTP_PROXY: proxy, NODE_USE_ENV_PROXY: '1' },
  });
  setTimeout(() => finish(1), 30000);
});
"
check telegram-and-discord-parse env PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m py_compile /opt/hermes/plugins/platforms/telegram/adapter.py /opt/hermes/plugins/platforms/discord/adapter.py /opt/hermes/tools/send_message_tool.py

if [ "$CLOUD_CLIS" = "true" ]; then
    check aws    aws --version
    check gcloud gcloud --version
    check az     az --version
fi

echo 'All smoke tests passed'
