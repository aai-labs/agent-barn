"""What an OpenClaw Agent with Browser on is given at start. See docs/features/agent-browser.md."""

# Pinned like the other runtime tools: the install script and the instructions below are
# written against this version's commands.
AGENT_BROWSER_VERSION = "0.45.0"

# On the volume, so the download happens once; restore points leave it out (it is
# reinstalled at the next start).
BROWSER_DIR = "/home/node/.openclaw/browser"

BROWSER_INSTRUCTIONS = f"""

## Browser

You have a headless browser: the `agent-browser` command, driving Chrome. Before you
first use it, run `agent-browser skills get core` and follow what it says. Use it for
pages that need a real browser: logging in, clicking through a web app, checking how a
page looks, screenshots. To read or search the web, keep using your web tools.

It is installed in the background when you start, so on a first start it may take a
minute to appear. If `agent-browser` is not found, read `{BROWSER_DIR}/install.log`.
Only `/home/node/.openclaw` survives a restart: install other browser tools (for
example Playwright) under `{BROWSER_DIR}`. A browser takes a lot of memory, so run
`agent-browser close` when you are done.
"""
