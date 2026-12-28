#!/bin/sh
set -e
export AGENT_RUNTIME_SETUP_READY_FILE=/tmp/agentbarn-runtime-setup-ready
rm -f "$AGENT_RUNTIME_SETUP_READY_FILE"
node /app/config/init-openclaw.js
python3 /app/config/retire-messaging.py openclaw /home/node/.openclaw
node /app/config/healthz-server.js &
python3 /app/config/communications-runtime-adapter.py &
python3 /app/config/agent-trigger-server.py &

PLUGIN_DIR="/home/node/.openclaw/local-plugins/telemetry-push"
mkdir -p "$PLUGIN_DIR"
cp /app/config/telemetry-push-index.js "$PLUGIN_DIR/index.js"
cp /app/config/telemetry-push-package.json "$PLUGIN_DIR/package.json"
cp /app/config/telemetry-push-plugin.json "$PLUGIN_DIR/openclaw.plugin.json"
# Loaded only for native channel Connections via plugins.load.paths.
OBSERVER_DIR="/home/node/.openclaw/local-plugins/agentbarn-observer"
mkdir -p "$OBSERVER_DIR"
cp /app/config/agentbarn-observer-index.js "$OBSERVER_DIR/index.js"
cp /app/config/agentbarn-observer-package.json "$OBSERVER_DIR/package.json"
cp /app/config/agentbarn-observer-plugin.json "$OBSERVER_DIR/openclaw.plugin.json"
if [ -f /app/config/bots.json ]; then
  BOT_ENV_DIR="/home/node/.openclaw/local-plugins/agentbarn-bot-env"
  mkdir -p "$BOT_ENV_DIR"
  cp /app/config/agentbarn-bot-env-index.js "$BOT_ENV_DIR/index.js"
  cp /app/config/agentbarn-bot-env-package.json "$BOT_ENV_DIR/package.json"
  cp /app/config/agentbarn-bot-env-plugin.json "$BOT_ENV_DIR/openclaw.plugin.json"
fi
TASKS_DIR="/home/node/.openclaw/local-plugins/agentbarn-tasks"
mkdir -p "$TASKS_DIR"
cp /app/config/agentbarn-tasks-index.js "$TASKS_DIR/index.js"
cp /app/config/agentbarn-tasks-package.json "$TASKS_DIR/package.json"
cp /app/config/agentbarn-tasks-plugin.json "$TASKS_DIR/openclaw.plugin.json"
LIVE_DIR="/home/node/.openclaw/local-plugins/agentbarn-live"
mkdir -p "$LIVE_DIR"
cp /app/config/agentbarn-live-index.js "$LIVE_DIR/index.js"
cp /app/config/agentbarn-live-package.json "$LIVE_DIR/package.json"
cp /app/config/agentbarn-live-plugin.json "$LIVE_DIR/openclaw.plugin.json"
WORKFLOWS_DIR="/home/node/.openclaw/local-plugins/agentbarn-workflows"
mkdir -p "$WORKFLOWS_DIR"
cp /app/config/agentbarn-workflows-index.js "$WORKFLOWS_DIR/index.js"
cp /app/config/agentbarn-workflows-package.json "$WORKFLOWS_DIR/package.json"
cp /app/config/agentbarn-workflows-plugin.json "$WORKFLOWS_DIR/openclaw.plugin.json"
NOTICES_DIR="/home/node/.openclaw/local-plugins/agentbarn-notices"
mkdir -p "$NOTICES_DIR"
cp /app/config/agentbarn-notices-index.js "$NOTICES_DIR/index.js"
cp /app/config/agentbarn-notices-package.json "$NOTICES_DIR/package.json"
cp /app/config/agentbarn-notices-plugin.json "$NOTICES_DIR/openclaw.plugin.json"
APPROVALS_DIR="/home/node/.openclaw/local-plugins/agentbarn-approvals"
mkdir -p "$APPROVALS_DIR"
cp /app/config/agentbarn-approvals-index.js "$APPROVALS_DIR/index.js"
cp /app/config/agentbarn-approvals-package.json "$APPROVALS_DIR/package.json"
cp /app/config/agentbarn-approvals-plugin.json "$APPROVALS_DIR/openclaw.plugin.json"
# Loaded only with room events via plugins.load.paths.
LISTEN_IN_DIR="/home/node/.openclaw/local-plugins/agentbarn-listen-in"
mkdir -p "$LISTEN_IN_DIR"
cp /app/config/agentbarn-listen-in-index.js "$LISTEN_IN_DIR/index.js"
cp /app/config/agentbarn-listen-in-package.json "$LISTEN_IN_DIR/package.json"
cp /app/config/agentbarn-listen-in-plugin.json "$LISTEN_IN_DIR/openclaw.plugin.json"
SLACK_ACCESS_DIR="/home/node/.openclaw/local-plugins/agentbarn-slack-access"
mkdir -p "$SLACK_ACCESS_DIR"
cp /app/config/agentbarn-slack-access-index.js "$SLACK_ACCESS_DIR/index.js"
cp /app/config/agentbarn-slack-access-package.json "$SLACK_ACCESS_DIR/package.json"
cp /app/config/agentbarn-slack-access-plugin.json "$SLACK_ACCESS_DIR/openclaw.plugin.json"
sh /app/config/legacy-workspace-migration.sh || echo "[start] legacy workspace migration failed; continuing"

OPENCLAW_VERSION="$(openclaw --version | cut -d' ' -f2)"
# The bin entry resolves to openclaw.mjs at the installed package root.
CORE_DIR="$(dirname "$(readlink -f "$(command -v openclaw)")")"
. /app/config/openclaw-plugins.sh
install_plugin @openclaw/firecrawl-plugin
for channel in $(echo "${AGENTBARN_NATIVE_CHANNELS:-}" | tr ',' ' '); do
  # Telegram ships inside the core package; there is no @openclaw/telegram.
  [ "$channel" = telegram ] && continue
  install_plugin "@openclaw/$channel"
done
case ",${AGENTBARN_NATIVE_CHANNELS:-}," in
  *,slack,*)
    if ! patch_slack_bot_rooms; then
      echo "[start] the Slack bot gate was not found; Slack bots are off until the next start"
      drop_slack_bots
    fi
    ;;
esac

# The gog wrapper installs here when Google Workspace is brokered through the
# credential gateway. Ahead of /usr/local/bin so agent commands resolve it first.
export PATH="/home/node/.local/bin:$PATH"

# Browser turned on: install agent-browser and Chrome onto the volume in the background,
# so a first start's download never holds the gateway back and a failure never stops it.
if [ -f /app/config/browser-setup.sh ]; then
  sh /app/config/browser-setup.sh &
fi

if [ -f /app/config/aai-cli-setup.sh ]; then
  sh /app/config/aai-cli-setup.sh || exit $?
fi

if [ -f /app/config/gog-setup.sh ]; then
  sh /app/config/gog-setup.sh || exit $?
fi
if [ -f /app/config/bots.json ]; then
  python3 /app/config/bot-setup.py
fi
if [ -n "${MEMORY_API_KEY:-}" ]; then
  python3 /app/config/memory-gateway-ready.py || true
fi
python3 /app/config/unfinished-tasks.py collect "$HOME/.openclaw" || true
python3 /app/config/unfinished-tasks.py report "$HOME/.openclaw" &
python3 /app/config/file-sync.py --once || true
python3 /app/config/file-sync.py &
touch "$AGENT_RUNTIME_SETUP_READY_FILE"
if [ -f /app/config/bots.json ]; then
  python3 /app/config/bot-setup.py --launch
  python3 /app/config/bot-setup.py --clean-jobs &
fi
exec openclaw gateway --allow-unconfigured
