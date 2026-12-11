#!/bin/sh
# Installs agent-browser and Chrome for Testing onto the Agent's volume, for an Agent whose
# Organization turned Browser on (docs/features/agent-browser.md). start.sh runs it in the
# background, so the gateway never waits for the download and a failure never stops the
# start: the Agent then runs without a browser, and the log says why.
#
# Idempotent: what is already on the volume is kept, so only the first start downloads.
# The image carries the libraries Chrome loads; Chrome itself stays out of it.
set -u

BROWSER_DIR="${AGENTBARN_BROWSER_DIR:-/home/node/.openclaw/browser}"
AGENT_BROWSER_VERSION="@AGENT_BROWSER_VERSION@"
# Chrome for Testing is ~414MB and agent-browser's package a little more; keep room
# for the Agent's own files after both.
MIN_FREE_KIB="${AGENTBARN_BROWSER_MIN_FREE_KIB:-716800}"
NPM_PREFIX="$BROWSER_DIR/npm"
BIN_DIR="${AGENTBARN_BROWSER_BIN_DIR:-/home/node/.local/bin}"
LOG="$BROWSER_DIR/install.log"

mkdir -p "$BROWSER_DIR/agent-browser" "$BIN_DIR" || exit 0
exec >>"$LOG" 2>&1
echo "[browser] $(date -u +%Y-%m-%dT%H:%M:%SZ) setup started"

# agent-browser keeps Chrome and its own state under ~/.agent-browser. The home directory
# is reset at every start; the volume is not.
home_dir="${HOME:-/home/node}/.agent-browser"
if [ ! -L "$home_dir" ]; then
  rm -rf "$home_dir"
  ln -s "$BROWSER_DIR/agent-browser" "$home_dir"
fi

# The bin directory is reset at every start too; link what the volume already holds.
[ -x "$NPM_PREFIX/bin/agent-browser" ] && ln -sf "$NPM_PREFIX/bin/agent-browser" "$BIN_DIR/agent-browser"

installed_version() {
  "$NPM_PREFIX/bin/agent-browser" --version 2>/dev/null | awk '{print $NF}'
}

chrome_present() {
  find "$BROWSER_DIR/agent-browser" -type f \( -name chrome -o -name chrome-headless-shell \) -perm -u+x 2>/dev/null | grep -q .
}

need_npm=true
[ "$(installed_version)" = "$AGENT_BROWSER_VERSION" ] && need_npm=false
need_chrome=true
chrome_present && need_chrome=false

if $need_npm || $need_chrome; then
  free_kib="$(df -Pk "$BROWSER_DIR" | awk 'NR==2 {print $4}')"
  if [ "${free_kib:-0}" -lt "$MIN_FREE_KIB" ]; then
    echo "[browser] only ${free_kib:-0}KiB free on the volume, ${MIN_FREE_KIB}KiB needed; not installing"
    exit 0
  fi
fi

if $need_npm; then
  echo "[browser] installing agent-browser@$AGENT_BROWSER_VERSION"
  if ! npm install -g --prefix "$NPM_PREFIX" --no-audit --no-fund "agent-browser@$AGENT_BROWSER_VERSION"; then
    echo "[browser] agent-browser install failed"
    exit 0
  fi
fi
ln -sf "$NPM_PREFIX/bin/agent-browser" "$BIN_DIR/agent-browser"

if $need_chrome; then
  echo "[browser] installing Chrome for Testing"
  if ! "$NPM_PREFIX/bin/agent-browser" install; then
    echo "[browser] Chrome install failed"
    exit 0
  fi
fi
echo "[browser] $(date -u +%Y-%m-%dT%H:%M:%SZ) ready: agent-browser $(installed_version)"
