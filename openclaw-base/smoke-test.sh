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

check python3        python3 --version
check "python>=3.12" python3 -c "import sys; assert sys.version_info >= (3, 12)"
check node           node --version
check npm            npm --version
check openclaw       openclaw --version
check msteams-plugin sh -c 'test "$(jq -r .version /opt/openclaw-preinstalled/npm/node_modules/@openclaw/msteams/package.json)" = "2026.8.2"'
check doctor-migration-interface sh -c 'openclaw doctor --help | grep -q -- "--fix" && openclaw doctor --help | grep -q -- "--non-interactive"'
check gog            gog --version
check git            git --version
check bash           bash --version
check jq             jq --version
check rg             rg --version
check curl           curl --version
check tini           tini -h
# Agents read PDF attachments (meeting transcripts, proposals) as text.
check pdftotext      pdftotext -v

# Chromium is deliberately absent -- web access goes through the shared firecrawl
# service, and an Agent with Browser turned on installs Chrome for Testing into its
# own volume at start. Assert the absence so a future change cannot quietly put a
# ~1.5GB browser into every Agent's image.
check no-chromium sh -c '! command -v chromium >/dev/null 2>&1 && [ ! -d /opt/playwright ]'

# The shared libraries that Chrome for Testing loads (docs/features/agent-browser.md).
# Without libglib it fails at launch with "libglib-2.0.so.0: cannot open shared object file".
check browser-libraries sh -c '
    for lib in libglib-2.0.so.0 libnss3.so libnspr4.so libatk-1.0.so.0 libatk-bridge-2.0.so.0 \
               libdbus-1.so.3 libcups.so.2 libxkbcommon.so.0 libasound.so.2 libgbm.so.1 \
               libXcomposite.so.1 libXdamage.so.1 libXfixes.so.3 libXrandr.so.2 \
               libpango-1.0.so.0 libcairo.so.2 libX11.so.6 libxcb.so.1 libXext.so.6 libexpat.so.1; do
        ldconfig -p | grep -q "$lib" || { echo "missing $lib"; exit 1; }
    done
    [ -d /usr/share/fonts/truetype/liberation ]
'

# The telemetry-push plugin correlates a reply to its chat through sessionKey /
# runId, and pairs tool results through toolCallId. OpenClaw exposes hook names
# only as types, so this asserts against the shipped declarations: enough to
# catch a release that renames a hook or drops a correlation field.
check telemetry-contract sh -c '
    types="$(npm root -g)/openclaw/dist/hook-types-"*.d.ts
    for token in message_received agent_end before_tool_call after_tool_call \
                 session_end sessionKey runId toolCallId; do
        grep -q "$token" $types || exit 1
    done
'

# patch-cron-compulsory-tools.mjs: a scheduled agent turn's own toolsAllow is joined with
# Agent Barn's compulsory tools, at the one entry every cron agent turn takes.
check cron-compulsory-tools-contract sh -c '
    cd "$(npm root -g)/openclaw/dist" || exit 1
    entry=$(grep -l "^async function runCronIsolatedAgentTurn(params) {" ./*.js) || exit 1
    grep -A1 "^async function runCronIsolatedAgentTurn(params) {" "$entry" | grep -q "params = withAgentBarnCompulsoryTools(params);" || exit 1
    node --input-type=module -e "
await import(\"$entry\");
const { withAgentBarnCompulsoryTools: withTools } = await import(\"./agentbarn-cron-compulsory-tools.js\");
const run = (toolsAllow) => withTools({ job: { payload: { kind: \"agentTurn\", message: \"m\", toolsAllow } } }).job.payload.toolsAllow;
const capped = run([\"web_search\"]);
for (const tool of [\"web_search\", \"agentbarn_task\", \"exec\", \"process\", \"read\", \"memory_search\", \"memory_get\"])
  if (!capped.includes(tool)) throw new Error(\"a capped job lacks \" + tool);
if (run([\"*\"]).length !== 1 || run(undefined) !== undefined) throw new Error(\"an uncapped job was changed\");
"
'

# patch-bot-fast-commands.mjs: a bot's "stop" and /approve skip OpenClaw's fast paths.
check bot-fast-commands-contract sh -c '
    cd "$(npm root -g)/openclaw/dist" || exit 1
    for entry in tryFastAbortFromMessage tryFastApproveFromMessage; do
        file=$(grep -l "^async function $entry(params) {" ./*.js) || exit 1
        grep -A1 "^async function $entry(params) {" "$file" | grep -q "if (params.ctx.SenderIsBot === true) return" || exit 1
    done
'

# patch-egress-proxy.mjs: guarded downloads follow the pod's egress proxy and its NO_PROXY.
check guarded-downloads-use-the-egress-proxy sh -c '
    cd "$(npm root -g)/openclaw/dist" || exit 1
    node --input-type=module -e "
import http from \"node:http\";
import { fetchWithSsrFGuard } from \"./plugin-sdk/ssrf-runtime.js\";
const seen = [];
const server = http.createServer((request, response) => { seen.push(request.url); response.end(); });
server.on(\"connect\", (request, socket) => { seen.push(request.url); socket.destroy(); });
await new Promise((ready) => server.listen(0, \"127.0.0.1\", ready));
const { port } = server.address();
for (const name of [\"http_proxy\", \"https_proxy\"]) process.env[name] = \"http://127.0.0.1:\" + port;
Object.assign(process.env, { no_proxy: \"127.0.0.1\", NODE_USE_ENV_PROXY: \"1\" });
await fetchWithSsrFGuard({ url: \"https://files.example.com/report.pdf\" }).catch(() => {});
await fetchWithSsrFGuard({ url: \"http://127.0.0.1:\" + port + \"/direct\", policy: { allowPrivateNetwork: true } });
if (seen.join() !== \"files.example.com:443,/direct\") throw new Error(seen.join());
process.exit(0);
"
'

if [ "$CLOUD_CLIS" = "true" ]; then
    check aws    aws --version
    check gcloud gcloud version
    check az     az version
fi

echo 'All smoke tests passed'
