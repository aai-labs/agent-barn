"""Drive Hermes's own browser tools in the real image, with the config and env the API gives an Agent.

With Browser on, a page served inside the container is opened, read, clicked and captured, and
Chrome keeps its sandbox. With Browser off, no browser tool is offered and web_search still is.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api.domains.agents.builders.hermes import HERMES_BROWSER_ENV, build_hermes_gateway_config

IN_CONTAINER = r"""
import http.server
import json
import os
import pathlib
import sys
import threading

sys.path.insert(0, "/opt/hermes")
home = pathlib.Path(os.environ["HERMES_HOME"])
home.mkdir(parents=True, exist_ok=True)
(home / "config.yaml").write_text(sys.argv[2])

from model_tools import get_tool_definitions

offered = {tool["function"]["name"] for tool in get_tool_definitions(quiet_mode=True)}
browser_tools = {name for name in offered if name.startswith("browser_")}
assert "web_search" in offered, "web_search is not offered"
if sys.argv[1] == "off":
    assert not browser_tools, f"Browser off still offers {sorted(browser_tools)}"
    sys.exit(0)

wanted = {"browser_navigate", "browser_snapshot", "browser_click", "browser_vision"}
assert wanted <= browser_tools, f"Browser on offers only {sorted(browser_tools)}"
assert "browser_exec" not in browser_tools, "Browser Use mode is on"

PAGES = {
    "/": b"<title>First</title><a href='/second'>Go on</a>",
    "/second": b"<title>Second</title><h1>Arrived</h1>",
}


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *args):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
threading.Thread(target=server.serve_forever, daemon=True).start()

from tools import browser_tool

opened = json.loads(browser_tool.browser_navigate(f"http://127.0.0.1:{server.server_port}/", task_id="ci"))
assert opened.get("success") and opened["title"] == "First", opened

renderers = 0
for proc in pathlib.Path("/proc").glob("[0-9]*"):
    if proc.name == str(os.getpid()):
        continue  # This script's own command line holds the strings looked for below.
    try:
        command = (proc / "cmdline").read_bytes().replace(bytes(1), b" ").decode()
        status = (proc / "status").read_text()
    except OSError:
        continue
    if "chrome-headless-shell" not in command:
        continue
    assert "--no-sandbox" not in command, command
    if "--type=renderer" in command:
        renderers += 1
        assert "Seccomp:\t2" in status, "a renderer runs outside Chrome's sandbox"
assert renderers, "no Chrome renderer is running"

page = json.loads(browser_tool.browser_snapshot(task_id="ci"))
link = next(line for line in page["snapshot"].splitlines() if "Go on" in line)
ref = "@" + link.split("ref=")[1].split("]")[0].split(",")[0]
clicked = json.loads(browser_tool.browser_click(ref, task_id="ci"))
assert clicked.get("success"), clicked
page = json.loads(browser_tool.browser_snapshot(task_id="ci"))
assert "Arrived" in page["snapshot"], page

# There is no model here to describe the screenshot, but it is saved first.
seen = browser_tool.browser_vision("What is on the page?", task_id="ci")
shots = list(home.rglob("browser_screenshot_*.png"))
assert shots and shots[0].stat().st_size, seen
browser_tool.cleanup_browser("ci")
"""


def docker(*args: str, **options) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], check=True, timeout=300, text=True, **options)


def main(image: str) -> None:
    config = build_hermes_gateway_config("litellm/openrouter/test-model", "http://127.0.0.1:9")
    # As service.py adds it when Firecrawl is configured, which is what offers web_search.
    config["web"] = {"backend": "firecrawl"}
    for browser, env in (("off", {}), ("on", HERMES_BROWSER_ENV)):
        env = {
            **env,
            "HERMES_HOME": "/tmp/hermes-home",
            "FIRECRAWL_API_KEY": "ci",
            "FIRECRAWL_API_URL": "http://127.0.0.1:9",
        }
        container = docker(
            *("run", "--detach", "--rm", "--network", "none"),
            # As in our pods, which set no seccomp profile: Docker's default one blocks the
            # user namespaces Chrome's sandbox is made of.
            *("--security-opt", "seccomp=unconfined"),
            *(part for name, value in env.items() for part in ("-e", f"{name}={value}")),
            *("--entrypoint", "sleep", image, "600"),
            stdout=subprocess.PIPE,
        ).stdout.strip()
        try:
            # agent-browser adds --no-sandbox when it sees this file. Our pods run on
            # containerd, which does not create it.
            docker("exec", "--user", "0", container, "rm", "-f", "/.dockerenv")
            docker("exec", container, "python3", "-c", IN_CONTAINER, browser, yaml.safe_dump(config))
        finally:
            docker("rm", "--force", container, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main(sys.argv[1])
