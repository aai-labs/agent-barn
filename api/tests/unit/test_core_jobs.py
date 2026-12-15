"""One pass of a job as a child process (`api/core/jobs.py`)."""

import os
import time
from pathlib import Path

import pytest

from api.core import jobs
from api.core.jobs import Job, JobStopped, run_job


@pytest.fixture
def entry_point(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Writes a module whose `main()` is `body`, importable by the child process."""
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(jobs, "POLL_SECONDS", 0.05)

    def write(body: str, timeout_seconds: int = 30) -> Job:
        lines = "".join(f"    {line}\n" for line in body.strip().splitlines())
        (tmp_path / "fake_job.py").write_text(f"import os, signal, sys, time\n\ndef main():\n{lines}")
        return Job("sweep", "* * * * *", timeout_seconds, "fake_job", 0)

    return write


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _pid(path: Path) -> int:
    deadline = time.monotonic() + 10
    while not path.exists() or not path.read_text():
        assert time.monotonic() < deadline, "the pass never started"
        time.sleep(0.02)
    return int(path.read_text())


def test_a_pass_runs_in_a_process_of_its_own(entry_point, tmp_path: Path) -> None:
    out = tmp_path / "pid"

    run_job(entry_point(f"open({str(out)!r}, 'w').write(str(os.getpid()))"))

    assert int(out.read_text()) != os.getpid()


def test_a_pass_that_exits_non_zero_fails_with_what_it_wrote_to_stderr(entry_point) -> None:
    job = entry_point("raise LookupError('provider returned 503')")

    with pytest.raises(RuntimeError, match=r"sweep exited with status 1\n(?s:.*)provider returned 503"):
        run_job(job)


def test_a_pass_that_calls_exit_zero_succeeds(entry_point) -> None:
    run_job(entry_point("sys.exit(0)"))


def test_a_pass_is_killed_at_its_time_limit(entry_point, tmp_path: Path) -> None:
    out = tmp_path / "pid"
    job = entry_point(f"open({str(out)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)", timeout_seconds=1)

    with pytest.raises(JobStopped, match="passed its 1s time limit"):
        run_job(job)

    assert not _alive(int(out.read_text()))


def test_a_pass_is_killed_when_its_runner_asks_it_to_stop(entry_point, tmp_path: Path) -> None:
    out = tmp_path / "pid"
    job = entry_point(f"open({str(out)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)")

    with pytest.raises(JobStopped, match="asked to stop"):
        run_job(job, stop_requested=lambda: out.exists() and bool(out.read_text()))

    assert not _alive(_pid(out))


def test_a_pass_that_ignores_the_stop_signal_is_killed_after_the_grace_period(
    entry_point, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "STOP_GRACE_SECONDS", 0.3)
    out = tmp_path / "pid"
    job = entry_point(
        f"signal.signal(signal.SIGTERM, signal.SIG_IGN)\nopen({str(out)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)"
    )

    with pytest.raises(JobStopped):
        run_job(job, stop_requested=lambda: out.exists() and bool(out.read_text()))

    assert not _alive(_pid(out))
