"""Make the pinned runtime use the egress proxy its environment names, where it does not.

- The WhatsApp bridge opens its chat socket without an agent, so Node connects it directly.
- The Telegram adapter gives its client the proxy outright, which overrides NO_PROXY for the
  platform address Agent Barn Telegram uses. The proxy refuses private addresses.
- Telegram and Discord log the proxy's URL, which carries the Agent's token.

Without proxy settings nothing changes. Fail the image build on source drift so a runtime
upgrade requires review.
"""

import sys
from pathlib import Path

ROOT = Path("/opt/hermes")
EDITS = {
    "scripts/whatsapp-bridge/bridge.js": (
        ("import express from 'express';\n", "import express from 'express';\nimport { globalAgent } from 'https';\n"),
        (
            "    auth: state,\n    logger,\n",
            "    auth: state,\n    ...(process.env.NODE_USE_ENV_PROXY === '1' ? { agent: globalAgent } : {}),\n    logger,\n",
        ),
    ),
    "plugins/platforms/telegram/adapter.py": (
        ("    resolve_proxy_url,\n", "    resolve_proxy_url,\n    safe_url_for_log,\n    should_bypass_proxy,\n"),
        (
            '            proxy_url = resolve_proxy_url("TELEGRAM_PROXY", target_hosts=proxy_targets)\n',
            (
                '            proxy_url = resolve_proxy_url("TELEGRAM_PROXY", target_hosts=proxy_targets)\n'
                '            if custom_base_url and should_bypass_proxy(custom_base_url.split("://", 1)[-1].split("/", 1)[0]):\n'
                "                proxy_url, fallback_ips = None, []\n"
            ),
        ),
        (
            'passing explicitly to HTTPXRequest: %s", self.name, proxy_url)\n',
            'passing explicitly to HTTPXRequest: %s", self.name, safe_url_for_log(proxy_url))\n',
        ),
    ),
    "plugins/platforms/discord/adapter.py": (
        (
            "import resolve_proxy_url, proxy_kwargs_for_bot\n",
            "import resolve_proxy_url, proxy_kwargs_for_bot, safe_url_for_log\n",
        ),
        (
            'Using proxy for Discord: %s", self.name, proxy_url)\n',
            'Using proxy for Discord: %s", self.name, safe_url_for_log(proxy_url))\n',
        ),
    ),
    "tools/send_message_tool.py": (
        (
            "            from gateway.platforms.base import resolve_proxy_url\n            _tg_proxy = ",
            "            from gateway.platforms.base import resolve_proxy_url, safe_url_for_log\n            _tg_proxy = ",
        ),
        (
            'Telegram send routed through proxy %s", _tg_proxy)\n',
            'Telegram send routed through proxy %s", safe_url_for_log(_tg_proxy))\n',
        ),
    ),
}


def patched(source, edits, name):
    if all(after in source for _, after in edits):
        return source
    for before, after in edits:
        if source.count(before) != 1:
            raise SystemExit(f"Hermes {name} changed; review the egress proxy patch")
        source = source.replace(before, after)
    return source


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT
    for name, edits in EDITS.items():
        target = root / name
        target.write_text(patched(target.read_text(encoding="utf-8"), edits, name), encoding="utf-8")


if __name__ == "__main__":
    main()
