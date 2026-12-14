"""Install Custom API connections saved while this Agent runs, for both runtimes.

`sync` asks Agent Barn for the isolated connections added or changed since this Agent started,
then writes each one's aai-cli profile and gateway token. Only a gateway token reaches the pod;
the connection's own credential stays in Agent Barn. The next start rebuilds all of this from
Agent Barn, so running `sync` again is always safe.
"""

import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from urllib.parse import urlsplit

UNAVAILABLE = "Agent Barn could not be reached, so nothing changed. Try again shortly."


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def fetch() -> dict:
    base = os.environ.get("INGEST_URL", "").rstrip("/")
    agent_id = os.environ.get("AGENT_ID", "")
    key = os.environ.get("INGEST_API_KEY", "")
    if not base or not agent_id or not key or urlsplit(base).scheme not in {"http", "https"}:
        raise RuntimeError("Custom API sync is not configured for this Agent. Restart this Agent.")
    request = urllib.request.Request(
        f"{base}/agents/{agent_id}/custom-api/sync",
        data=b"{}",
        method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(request, timeout=30) as response:
            return json.loads(response.read(1_000_000))
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read(65536)).get("detail")
        except (OSError, ValueError, AttributeError):
            detail = None
        raise RuntimeError(detail if isinstance(detail, str) and error.code != 401 else UNAVAILABLE) from None
    except (OSError, ValueError):
        raise RuntimeError(UNAVAILABLE) from None


def without_profile(text: str, profile: str) -> str:
    """The config without the profile's table and its sub-tables (such as its headers)."""
    kept, skipping = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            name = stripped.strip("[]").strip()
            skipping = name == f"profiles.{profile}" or name.startswith(f"profiles.{profile}.")
        if not skipping:
            kept.append(line)
    return "\n".join(kept)


def write_atomically(path: str, text: str) -> None:
    """Replace the file in one step, so an aai-cli command running meanwhile never reads half of it."""
    try:
        import tomllib

        tomllib.loads(text)
    except ImportError:
        pass
    directory = os.path.dirname(path)
    fd, temp = tempfile.mkstemp(dir=directory, prefix=".config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as output:
            output.write(text)
        if os.path.exists(path):
            os.chmod(temp, os.stat(path).st_mode & 0o777)
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.remove(temp)
        raise


def install(data: dict) -> None:
    config_path, manifest_path = data["config_path"], data["manifest_path"]
    connections = data["connections"]
    # Record entries first, as startup does, so the next start removes them even if this stops midway.
    recorded = []
    if os.path.exists(manifest_path):
        with open(manifest_path) as manifest:
            recorded = [line.strip() for line in manifest]
    with open(manifest_path, "a") as manifest:
        for connection in connections:
            if connection["secret_name"] not in recorded:
                manifest.write(connection["secret_name"] + "\n")
    # One at a time: aai-cli rewrites its whole store on each write and does not lock it.
    for connection in connections:
        subprocess.run(
            ["aai-cli", "--config", config_path, "secrets", "set", connection["secret_name"]],
            input=connection["token"],
            text=True,
            check=True,
            capture_output=True,
            timeout=30,
        )
    with open(config_path) as config:
        text = config.read()
    for connection in connections:
        text = without_profile(text, connection["profile"])
    blocks = "\n\n".join(connection["profile_toml"] for connection in connections)
    write_atomically(config_path, text.rstrip("\n") + "\n\n" + blocks + "\n")


def main() -> int:
    if sys.argv[1:] != ["sync"]:
        return fail("Usage: agentbarn_custom_api.py sync")
    try:
        data = fetch()
    except RuntimeError as error:
        return fail(str(error))
    connections = data.get("connections") or []
    if not connections:
        print(
            "Nothing to sync: no Custom API connection was saved since this Agent started. If one was "
            "just saved, check it was saved for this Agent; a connection that is not isolated needs a restart."
        )
        return 0
    try:
        install(data)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return fail("The connections could not be installed. Restart this Agent to apply them.")
    print("## Custom API connections now available\n")
    for connection in connections:
        print(
            f"- {connection['slug']}: {connection['name']} ({connection['base_url']}), `--profile {connection['profile']}`"
        )
    print("\n" + data["usage"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
