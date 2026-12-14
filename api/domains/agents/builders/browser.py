"""What an OpenClaw Agent with Browser on is given at start. See docs/features/agent-browser.md."""

# Pinned like the other runtime tools: the install script and the instructions below are
# written against this version's commands.
AGENT_BROWSER_VERSION = "0.45.0"

# On the volume, so the download happens once; restore points leave it out (it is
# reinstalled at the next start).
BROWSER_DIR = "/home/node/.openclaw/browser"

BROWSER_INSTRUCTIONS = f"""

## Browser

You have a headless browser, the `agent-browser` command. Before first use, run
`agent-browser skills get core` and follow it. Use it for logins, web apps and
screenshots; use web tools to read and search. It installs at start; if
it is missing, read `{BROWSER_DIR}/install.log`. Only `/home/node/.openclaw` survives
a restart, so install other browser tools under `{BROWSER_DIR}`. Run
`agent-browser close` when done. Never pass `--no-sandbox`.
"""
