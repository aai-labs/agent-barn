"""Check the proposed merge tree against its base, including deletions and renames.

A promotion (staging to main) carries many pull requests that each passed this
gate when they merged. When the combined diff fails, the range is split into the
commits along the head's first-parent line and each is judged on its own: a merge
by the Runtime-Unchanged trailer on its pull request's head, as when it merged,
and any other commit (a squash merge or direct push) by its own message.
"""

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from api.runtime_manifest import ROOT, RUNTIMES, compile_manifests

SCOPED = re.compile(r"api/domains/agents/(?:scripts/(openclaw|hermes)/|builders/(openclaw|hermes)\.py$)")
SHARED = re.compile(
    r"api/domains/(?:agents/(?:builders/|scripts/|aai_cli_skills/|service\.py|runtime_policy\.py|.*_artifacts\.py)"
    r"|file_sync/rules\.py|templates/renderer\.py|integrations/(?:runtime\.py|plugins/)"
    r"|mcp_servers/runtime\.py|custom_api/runtime\.py)"
)
# Squash merges keep each commit's message in the body, where git no longer parses trailers.
EXEMPTION = re.compile(r"^Runtime-Unchanged:[ \t]*(\S.*)$", re.MULTILINE)


@dataclass(frozen=True)
class Unit:
    """One commit on the head's first-parent line: the change it brought and its exemption."""

    label: str
    changes: dict[str, str]
    reason: str


def scope(manifests: dict, changes: dict[str, str]) -> tuple[set[str], set[str]]:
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
    return needed, covered


def check(directory: Path, changes: dict[str, str], trailers: str, units: list[Unit] | None = None) -> None:
    manifests = compile_manifests(directory)
    needed, covered = scope(manifests, changes)
    missing = needed - covered
    if not missing:
        return
    reason = trailers.strip()
    if reason and not covered:
        print(f"Runtime change exemption for {sorted(missing)}: {reason}")
        return
    failing = [unit for unit in units or [] if not unit_passes(manifests, unit, covered)]
    if units and not failing:
        return
    detail = f" Not covered or exempt: {', '.join(unit.label for unit in failing)}." if failing else ""
    raise ValueError(
        f"Add a new api/runtime-changes/*.json entry for {sorted(missing)}.{detail} See docs/guidelines/testing.md."
    )


def unit_passes(manifests: dict, unit: Unit, covered: set[str]) -> bool:
    needed, own = scope(manifests, unit.changes)
    missing = needed - own - covered
    if not missing:
        return True
    if unit.reason and not own:
        print(f"Runtime change exemption for {sorted(missing)} in {unit.label}: {unit.reason}")
        return True
    return False


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.check_output(["git", *args], text=True, cwd=cwd)


def diff(base: str, head: str, cwd: Path | None = None) -> dict[str, str]:
    fields = git("diff", "--no-renames", "--name-status", "-z", base, head, cwd=cwd).split("\0")[:-1]
    return dict(zip(fields[1::2], fields[::2], strict=True))


def trailer(commit: str, cwd: Path | None = None) -> str:
    return git("show", "-s", "--format=%(trailers:key=Runtime-Unchanged,valueonly)", commit, cwd=cwd).strip()


def exemption(commit: str, cwd: Path | None = None) -> str:
    if reason := trailer(commit, cwd):
        return reason
    match = EXEMPTION.search(git("show", "-s", "--format=%B", commit, cwd=cwd))
    return match[1].strip() if match else ""


def first_parent_units(base: str, head: str, cwd: Path | None = None) -> list[Unit]:
    units = []
    for commit in git("rev-list", "--first-parent", head, f"^{base}", cwd=cwd).split():
        commit, *parents = git("rev-list", "--parents", "-n", "1", commit, cwd=cwd).split()
        if not parents:
            continue
        # A merge is judged as its pull request was: by the trailer on the merged head.
        reason = trailer(parents[1], cwd) if len(parents) > 1 else ""
        subject = git("show", "-s", "--format=%h %s", commit, cwd=cwd).strip()
        units.append(Unit(subject, diff(parents[0], commit, cwd), reason or exemption(commit, cwd)))
    return units


if __name__ == "__main__":
    base, head = sys.argv[1:]
    check(ROOT / "runtime-changes", diff(base, "HEAD"), trailer(head), first_parent_units(base, head))
