"""Remove Garage Compose projects left behind by test runs that were killed before teardown.

Testcontainers' reaper never sees these: provision_garage.py starts them through Compose,
so a killed run leaves a restarting container, its network and its volumes behind.
"""

import getpass
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

PROJECT_PREFIX = "agentbarn-garage-"
# Every Compose-started test Garage lives for one test (minutes). Age, not a missing state
# dir, marks it abandoned: pytest keeps a killed run's temp dir, and with a shared daemon
# another session's live dir is not visible from here.
ABANDONED_AFTER = timedelta(hours=3)


def _docker(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *arguments], capture_output=True, text=True, check=False, timeout=15)


def _test_owned(environment_file: str) -> bool:
    """State from pytest's tmp_path or the persistent_garage helper, never a developer's Garage."""
    temporary = Path(tempfile.gettempdir()).resolve()
    path = Path(environment_file)
    if path.is_relative_to(temporary / f"pytest-of-{getpass.getuser()}"):
        return True
    return path.is_relative_to(temporary) and path.relative_to(temporary).parts[0].startswith(
        "agentbarn-garage-deployment-"
    )


def abandoned_projects(now: datetime) -> set[str]:
    listing = _docker(
        "ps",
        "-a",
        "--filter",
        "label=com.docker.compose.project",
        "--format",
        '{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.environment_file"}}\t'
        "{{.CreatedAt}}",
    )
    if listing.returncode:
        return set()
    abandoned, keep = set(), set()
    for line in listing.stdout.splitlines():
        project, environment_file, created = line.split("\t")
        if not project.startswith(PROJECT_PREFIX):
            continue
        # CreatedAt looks like "2026-11-30 13:59:42 +0300 EAT".
        created_at = datetime.strptime(" ".join(created.split()[:3]), "%Y-%m-%d %H:%M:%S %z")
        if environment_file and _test_owned(environment_file) and now - created_at > ABANDONED_AFTER:
            abandoned.add(project)
        else:
            keep.add(project)
    return abandoned - keep


def remove_abandoned_garage_projects() -> None:
    # Best effort: a slow or missing Docker must never fail the test session.
    try:
        for project in sorted(abandoned_projects(datetime.now(UTC))):
            label = f"label=com.docker.compose.project={project}"
            # Containers first: Docker refuses to remove a network or volume still in use.
            for list_arguments, remove_arguments in (
                (("ps", "-aq"), ("rm", "-f")),
                (("network", "ls", "-q"), ("network", "rm")),
                (("volume", "ls", "-q"), ("volume", "rm")),
            ):
                ids = _docker(*list_arguments, "--filter", label).stdout.split()
                if ids:
                    _docker(*remove_arguments, *ids)
    except OSError, subprocess.TimeoutExpired, ValueError:
        return
