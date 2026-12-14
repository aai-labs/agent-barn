#!/bin/sh
# Installs agent-browser and Chrome for Testing onto the Agent's volume, for an Agent whose
# Organization turned Browser on (docs/features/agent-browser.md). start.sh runs it in the
# background, so the gateway never waits for the download and a failure never stops the
# start: the Agent then runs without a browser, or with the one it had, and the log says why.
#
# What is already on the volume is kept, so a start downloads only what changed: agent-browser
# when its pinned version changes, Chrome when a newer Stable is out. The image carries the
# libraries Chrome loads; Chrome itself stays out of it.
set -u

BROWSER_DIR="${AGENTBARN_BROWSER_DIR:-/home/node/.openclaw/browser}"
AGENT_BROWSER_VERSION="@AGENT_BROWSER_VERSION@"
# Chrome for Testing is ~414MB and agent-browser's package a little more; keep room
# for the Agent's own files after both.
MIN_FREE_KIB="${AGENTBARN_BROWSER_MIN_FREE_KIB:-716800}"
NPM_PREFIX="$BROWSER_DIR/npm"
BIN_DIR="${AGENTBARN_BROWSER_BIN_DIR:-/home/node/.local/bin}"
LOG="$BROWSER_DIR/install.log"
BROWSERS="$BROWSER_DIR/agent-browser/browsers"
# Names the Chrome whose install finished. agent-browser extracts Chrome in place and counts
# any directory holding a `chrome` as installed, so an install cut short would otherwise pass.
MARKER="$BROWSER_DIR/chrome-installed"
# Where `agent-browser install` itself reads which Chrome is current.
CHROME_VERSIONS_URL="https://googlechromelabs.github.io/chrome-for-testing/last-known-good-versions-with-downloads.json"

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

installed_chrome="$(cat "$MARKER" 2>/dev/null)"
if [ -z "$installed_chrome" ] || [ ! -x "$BROWSERS/$installed_chrome/chrome" ]; then
  installed_chrome=""
fi

# Any other Chrome is an install cut short, or one an update left behind.
for dir in "$BROWSERS"/chrome-*; do
  [ -e "$dir" ] || continue
  [ "${dir##*/}" = "$installed_chrome" ] && continue
  echo "[browser] removing ${dir##*/}, not a finished install"
  rm -rf "$dir"
done

current_chrome="$(node -e '
  fetch(process.argv[1], { signal: AbortSignal.timeout(20000) })
    .then((r) => r.json())
    .then((d) => console.log(d.channels.Stable.version))
' "$CHROME_VERSIONS_URL" 2>/dev/null)"

need_npm=true
[ "$(installed_version)" = "$AGENT_BROWSER_VERSION" ] && need_npm=false
need_chrome=true
if [ -n "$installed_chrome" ]; then
  if [ -z "$current_chrome" ]; then
    echo "[browser] could not look up the current Chrome; keeping $installed_chrome"
    need_chrome=false
  elif [ "$installed_chrome" = "chrome-$current_chrome" ]; then
    need_chrome=false
  # [c] keeps grep's own command line from matching.
  elif grep -qsa "/browsers/$installed_chrome/[c]hrome" /proc/[0-9]*/cmdline; then
    echo "[browser] $installed_chrome is running; updating it at the next start"
    need_chrome=false
  fi
fi

# A new Chrome comes down beside the installed one, which goes only once the new one runs.
# Without room for both, the installed one makes way first.
replace_first=false
if $need_npm || $need_chrome; then
  free_kib="$(df -Pk "$BROWSER_DIR" | awk 'NR==2 {print $4}')"
  if [ "${free_kib:-0}" -lt "$MIN_FREE_KIB" ]; then
    freed_kib=0
    if $need_chrome && [ -n "$installed_chrome" ]; then
      freed_kib="$(du -sk "$BROWSERS/$installed_chrome" | awk '{print $1}')"
      replace_first=true
    fi
    if [ "$(( ${free_kib:-0} + ${freed_kib:-0} ))" -lt "$MIN_FREE_KIB" ]; then
      echo "[browser] only ${free_kib:-0}KiB free on the volume, ${MIN_FREE_KIB}KiB needed; not installing"
      exit 0
    fi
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
  if $replace_first; then
    echo "[browser] removing $installed_chrome first: no room for two Chromes"
    rm -f "$MARKER"
    rm -rf "${BROWSERS:?}/$installed_chrome"
    installed_chrome=""
  fi
  echo "[browser] installing Chrome for Testing"
  "$NPM_PREFIX/bin/agent-browser" install
  status=$?
  new_chrome="$(ls "$BROWSERS" 2>/dev/null | grep '^chrome-' | grep -vxF "$installed_chrome" | sort -V | tail -n 1)"
  if [ "$status" -ne 0 ] || [ -z "$new_chrome" ] || ! "$BROWSERS/$new_chrome/chrome" --version >/dev/null 2>&1; then
    if [ -n "$installed_chrome" ]; then
      echo "[browser] Chrome update failed; keeping $installed_chrome"
    else
      echo "[browser] Chrome install failed"
    fi
    [ -n "$new_chrome" ] && rm -rf "${BROWSERS:?}/$new_chrome"
    exit 0
  fi
  echo "$new_chrome" >"$MARKER"
  if [ -n "$installed_chrome" ]; then
    echo "[browser] replaced $installed_chrome with $new_chrome"
    rm -rf "${BROWSERS:?}/$installed_chrome"
  fi
fi
echo "[browser] $(date -u +%Y-%m-%dT%H:%M:%SZ) ready: agent-browser $(installed_version), $(cat "$MARKER")"
