"""Check the proposed merge tree against its base, including deletions and renames."""

import re
import subprocess
import sys
from pathlib import Path

from api.runtime_manifest import ROOT, RUNTIMES, compile_manifests

SCOPED = re.compile(r"api/domains/agents/(?:scripts/(openclaw|hermes)/|builders/(openclaw|hermes)\.py$)")
SHARED = re.compile(
    r"api/domains/(?:agents/(?:builders/|scripts/|aai_cli_skills/|service\.py|runtime_policy\.py|.*_artifacts\.py)"
    r"|file_sync/rules\.py|templates/renderer\.py|integrations/(?:runtime\.py|plugins/)"
    r"|mcp_servers/runtime\.py|custom_api/runtime\.py)"
)


def check(directory: Path, changes: dict[str, str], trailers: str) -> None:
    manifests = compile_manifests(directory)
    needed: set[str] = set()
    covered: set[str] = set()
    for path, status in changes.items():
        if path.startswith("api/runtime-changes/"):
            if status != "A":
                raise ValueError(f"Runtime changes are append-only: {path}")
            covered.update(name for name, data in manifests.items() if Path(path).stem in data["entries"])
        elif match := SCOPED.match(path):
            needed.add(match[1] or match[2])
        elif SHARED.match(path):
            needed.update(RUNTIMES)
    missing = needed - covered
    if not missing:
        return
    reason = trailers.strip()
    if reason and not covered:
        print(f"Runtime change exemption for {sorted(missing)}: {reason}")
        return
    raise ValueError(
        f"Add a new api/runtime-changes/*.json entry for {sorted(missing)}. See docs/guidelines/testing.md."
    )


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


if __name__ == "__main__":
    base, head = sys.argv[1:]
    fields = git("diff", "--no-renames", "--name-status", "-z", base, "HEAD").split("\0")[:-1]
    changes = dict(zip(fields[1::2], fields[::2], strict=True))
    trailers = git("show", "-s", "--format=%(trailers:key=Runtime-Unchanged,valueonly)", head)
    check(ROOT / "runtime-changes", changes, trailers)
