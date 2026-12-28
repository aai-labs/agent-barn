"""The API pod's probes check only the product API, so start.sh has to bring the
Internal API back itself. Without that, one crash stops Agent telemetry and
Hindsight's settings until somebody restarts the pod."""

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to, none

_START_SCRIPT = Path(__file__).parents[2] / "start.sh"


def _command(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def started(tmp_path):
    """start.sh with both servers replaced: the internal one crashes once, then stays up."""
    starts = tmp_path / "starts"
    _command(tmp_path, "uvicorn", f'echo "$@" >> {starts}\n[ "$(wc -l < {starts})" -gt 1 ] && exec sleep 60\nexit 3')
    _command(tmp_path, "fastapi", "exec sleep 60")
    log = tmp_path / "log"
    with log.open("w") as output:
        process = subprocess.Popen(
            ["sh", str(_START_SCRIPT)],
            env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        yield process, starts, log
    finally:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def test_a_crashed_internal_api_is_started_again_beside_a_running_product_api(started):
    process, starts, log = started

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not (starts.exists() and len(starts.read_text().splitlines()) == 2):
        time.sleep(0.1)

    command = "api.internal_main:app --host 0.0.0.0 --port 8001"
    assert_that(starts.read_text().splitlines(), equal_to([command, command]))
    assert_that(log.read_text(), contains_string("exited with status 3"))
    assert_that(process.poll(), none())
