#!/bin/sh
# Temporary AF-589 check for runtime changelog enforcement.
set -e
export AGENT_RUNTIME_SETUP_READY_FILE=/tmp/agentbarn-runtime-setup-ready
rm -f "$AGENT_RUNTIME_SETUP_READY_FILE"
python3 /app/config/retire-messaging.py hermes /opt/data
python3 /app/config/healthz-server.py &
python3 /app/config/communications-runtime-adapter.py &
python3 /app/config/agent-trigger-server.py &

mkdir -p /opt/data/plugins/telemetry-push /opt/data/memories /workspace


if [ ! -f /opt/data/memories/USER.md ]; then
    cp /app/config/USER.md /opt/data/memories/USER.md
fi

cp /app/config/SOUL.md /opt/data/SOUL.md
if [ -f /app/config/bots.json ]; then
    python3 /app/config/bot-setup.py --sync-allowlists
fi
python3 /app/config/config-merge.py /app/config/hermes-config.yaml /opt/data/config.yaml \
    || cp /app/config/hermes-config.yaml /opt/data/config.yaml

# Remove any stale .env from the PVC — all vars are injected via k8s Secret.
# A persisted .env takes precedence over system env and would cause stale
# values (e.g. old home channel) to survive pod restarts.
rm -f /opt/data/.env

# Keep 7 days of cron sessions in state.db: once now, before the gateway writes to it,
# then daily, since Hermes' own prune runs only at gateway start. Runs in Hermes' venv.
/opt/hermes/.venv/bin/python /app/config/session-prune.py || true
/opt/hermes/.venv/bin/python /app/config/session-prune.py --every 86400 &

python3 /app/config/memory-setup.py
if [ -n "${MEMORY_API_KEY:-}" ]; then
  export HINDSIGHT_API_KEY="$MEMORY_API_KEY"
  python3 /app/config/memory-gateway-ready.py || true
fi

cp /app/config/telemetry-push-plugin.yaml /opt/data/plugins/telemetry-push/plugin.yaml
cp /app/config/telemetry-push-init.py /opt/data/plugins/telemetry-push/__init__.py
# Enabled only for native gateway Connections via plugins.enabled.
mkdir -p /opt/data/plugins/agentbarn-observer
cp /app/config/agentbarn-observer-plugin.yaml /opt/data/plugins/agentbarn-observer/plugin.yaml
cp /app/config/agentbarn-observer-init.py /opt/data/plugins/agentbarn-observer/__init__.py
mkdir -p /opt/data/plugins/agentbarn-tasks
cp /app/config/agentbarn-tasks-plugin.yaml /opt/data/plugins/agentbarn-tasks/plugin.yaml
cp /app/config/agentbarn-tasks-init.py /opt/data/plugins/agentbarn-tasks/__init__.py
mkdir -p /opt/data/plugins/agentbarn-workflows
cp /app/config/agentbarn-workflows-plugin.yaml /opt/data/plugins/agentbarn-workflows/plugin.yaml
cp /app/config/agentbarn-workflows-init.py /opt/data/plugins/agentbarn-workflows/__init__.py
mkdir -p /opt/data/plugins/agentbarn-notices
cp /app/config/agentbarn-notices-plugin.yaml /opt/data/plugins/agentbarn-notices/plugin.yaml
cp /app/config/agentbarn-notices-init.py /opt/data/plugins/agentbarn-notices/__init__.py
# Enabled only for Agents with listen-in rooms via plugins.enabled.
mkdir -p /opt/data/plugins/agentbarn-listen-in
cp /app/config/agentbarn-listen-in-plugin.yaml /opt/data/plugins/agentbarn-listen-in/plugin.yaml
cp /app/config/agentbarn-listen-in-init.py /opt/data/plugins/agentbarn-listen-in/__init__.py
mkdir -p /opt/data/plugins/agentbarn-slack-access
cp /app/config/slack-access-plugin.yaml /opt/data/plugins/agentbarn-slack-access/plugin.yaml
cp /app/config/slack-access-init.py /opt/data/plugins/agentbarn-slack-access/__init__.py
# Enabled only for a Slack Connection with a Custom Slack server.
mkdir -p /opt/data/plugins/agentbarn-slack-compat
cp /app/config/slack-compat-plugin.yaml /opt/data/plugins/agentbarn-slack-compat/plugin.yaml
cp /app/config/slack-compat-init.py /opt/data/plugins/agentbarn-slack-compat/__init__.py
python3 /app/config/listen-in-check.py /opt/data/config.yaml

for f in IDENTITY.md AGENTS.md TOOLS.md BOOT.md HEARTBEAT.md; do
    cp /app/config/$f /workspace/$f
done

# The gog wrapper installs here when Google Workspace is brokered through the
# credential gateway. Ahead of /usr/local/bin so agent commands resolve it first.
export PATH="/home/hermes/.local/bin:$PATH"

if [ -f /app/config/aai-cli-setup.sh ]; then
  sh /app/config/aai-cli-setup.sh || exit $?
fi

if [ -f /app/config/gog-setup.sh ]; then
  sh /app/config/gog-setup.sh || exit $?
fi

# /workspace persists across restarts (PVC). The personality files above are
# overwritten from the configmap every boot, but skills are additive — prune
# them so a skill from a removed integration can't linger from a previous boot.
rm -rf /workspace/skills

if [ -f /app/config/skills.json ]; then
  python3 - <<'PYEOF'
import json, pathlib
manifest = json.loads(open('/app/config/skills.json').read())
skills_dir = pathlib.Path('/workspace/skills')
written = 0
for entry in manifest:
    dest = (skills_dir / entry['path']).resolve()
    if not str(dest).startswith(str(skills_dir.resolve())):
        continue
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(entry['content'])
    written += 1
print(f'[hermes-start] Wrote {written} skill files')
PYEOF
fi

if [ -f /app/config/bots.json ]; then
    python3 /app/config/bot-setup.py
fi

python3 /app/config/unfinished-tasks.py collect /opt/data || true
python3 /app/config/unfinished-tasks.py report /opt/data &

python3 /app/config/file-sync.py --once || true
python3 /app/config/file-sync.py &

# Pinned Hermes never runs BOOT.md; OpenClaw bundles a gateway:startup hook for it.
touch "$AGENT_RUNTIME_SETUP_READY_FILE"
python3 /app/config/boot-run.py &
if [ -f /app/config/bots.json ]; then
    python3 /app/config/bot-setup.py --launch
fi
exec hermes gateway run
