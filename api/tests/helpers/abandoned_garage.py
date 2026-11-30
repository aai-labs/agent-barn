"""Remove Garage Compose projects left behind by test runs that were killed before teardown.

Testcontainers' reaper never sees these: provision_garage.py starts them through Compose,
so a killed run leaves a restarting container, its network and its volumes behind.
"""

import subprocess
import tempfile
from pathlib import Path

PROJECT_PREFIX = "agentbarn-garage-"


def _docker(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *arguments], capture_output=True, text=True, check=False, timeout=60)


def abandoned_projects() -> set[str]:
    """Projects whose every container was configured from a temp directory that no longer exists."""
    listing = _docker(
        "ps",
        "-a",
        "--filter",
        "label=com.docker.compose.project",
        "--format",
        '{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.environment_file"}}',
    )
    if listing.returncode:
        return set()
    temporary = Path(tempfile.gettempdir()).resolve()
    abandoned, live = set(), set()
    for line in listing.stdout.splitlines():
        project, _, environment_file = line.partition("\t")
        if not project.startswith(PROJECT_PREFIX):
            continue
        # Only test-owned state lives under the temp dir; a developer's Garage is never touched.
        if (
            environment_file
            and Path(environment_file).is_relative_to(temporary)
            and not Path(environment_file).exists()
        ):
            abandoned.add(project)
        else:
            live.add(project)
    return abandoned - live


def remove_abandoned_garage_projects() -> None:
    try:
        projects = abandoned_projects()
    except FileNotFoundError, subprocess.TimeoutExpired:
        return
    for project in sorted(projects):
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
