"""browser-setup.sh run against fake npm, node, df and agent-browser (docs/features/agent-browser.md)."""

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to, is_not

from api.domains.agents.builders.browser import AGENT_BROWSER_VERSION
from api.domains.agents.builders.openclaw import BROWSER_SETUP_SH

ENOUGH_ROOM_KIB = 2_000_000

FAKE_NPM = """#!/bin/sh
echo "npm $*" >>"$CALLS"
[ -n "${FAKE_NPM_FAILS:-}" ] && exit 1
while [ $# -gt 0 ]; do
  case "$1" in --prefix) prefix="$2"; shift ;; agent-browser@*) version="${1#agent-browser@}" ;; esac
  shift
done
mkdir -p "$prefix/bin"
sed "s/@VERSION@/$version/" "$FAKES/agent-browser" >"$prefix/bin/agent-browser"
chmod +x "$prefix/bin/agent-browser"
"""

# Installs the Chrome FAKE_CHROME_DOWNLOAD names the way agent-browser does: extracted in place,
# so an install cut short leaves a `chrome` behind.
FAKE_AGENT_BROWSER = """#!/bin/sh
case "$1" in
  --version) echo "agent-browser @VERSION@" ;;
  install)
    echo "agent-browser install" >>"$CALLS"
    dir="$HOME/.agent-browser/browsers/chrome-$FAKE_CHROME_DOWNLOAD"
    mkdir -p "$dir"
    if [ -n "${FAKE_INSTALL_CUT_SHORT:-}" ]; then
      printf '#!/bin/sh\\nexit 1\\n' >"$dir/chrome"; chmod +x "$dir/chrome"; exit 1
    fi
    if [ -n "${FAKE_CHROME_BROKEN:-}" ]; then
      printf '#!/bin/sh\\nexit 1\\n' >"$dir/chrome"; chmod +x "$dir/chrome"; exit 0
    fi
    printf '#!/bin/sh\\necho Chrome\\n' >"$dir/chrome"; chmod +x "$dir/chrome"
    ;;
esac
"""

FAKE_NODE = """#!/bin/sh
[ -n "${FAKE_CURRENT_CHROME:-}" ] || exit 1
echo "$FAKE_CURRENT_CHROME"
"""

FAKE_DF = """#!/bin/sh
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/fake 2000000 0 $FAKE_FREE_KIB 0% /"
"""


@dataclass
class Pod:
    root: Path

    @property
    def volume(self) -> Path:
        return self.root / "volume" / "browser"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def bin(self) -> Path:
        return self.root / "local-bin"

    @property
    def browsers(self) -> Path:
        return self.volume / "agent-browser" / "browsers"

    @property
    def calls(self) -> list[str]:
        path = self.root / "calls"
        return path.read_text().splitlines() if path.exists() else []

    @property
    def log(self) -> str:
        return (self.volume / "install.log").read_text()

    def chromes(self) -> list[str]:
        return sorted(p.name for p in self.browsers.glob("chrome-*")) if self.browsers.exists() else []

    def marker(self) -> str | None:
        path = self.volume / "chrome-installed"
        return path.read_text().strip() if path.exists() else None

    def start(self, *, current_chrome="159.0.1", download=None, free_kib=ENOUGH_ROOM_KIB, **env) -> None:
        """One Agent start: a fresh home and bin directory over the same volume."""
        (self.root / "calls").unlink(missing_ok=True)
        shutil.rmtree(self.home, ignore_errors=True)
        shutil.rmtree(self.bin, ignore_errors=True)
        self.home.mkdir()
        script = self.root / "browser-setup.sh"
        script.write_text(BROWSER_SETUP_SH)
        result = subprocess.run(
            ["sh", str(script)],
            env={
                "PATH": f"{self.root / 'fakes'}:/usr/bin:/bin",
                "HOME": str(self.home),
                "AGENTBARN_BROWSER_DIR": str(self.volume),
                "AGENTBARN_BROWSER_BIN_DIR": str(self.bin),
                "CALLS": str(self.root / "calls"),
                "FAKES": str(self.root / "fakes"),
                "FAKE_CURRENT_CHROME": current_chrome or "",
                "FAKE_CHROME_DOWNLOAD": download or current_chrome or "159.0.1",
                "FAKE_FREE_KIB": str(free_kib),
                **env,
            },
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        # The script never fails the start, whatever goes wrong.
        assert_that(result.returncode, equal_to(0))


@pytest.fixture
def pod(tmp_path) -> Pod:
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    for name, body in {
        "npm": FAKE_NPM,
        "agent-browser": FAKE_AGENT_BROWSER,
        "node": FAKE_NODE,
        "df": FAKE_DF,
    }.items():
        (fakes / name).write_text(body)
        (fakes / name).chmod(0o755)
    return Pod(tmp_path)


def test_a_first_start_installs_agent_browser_and_chrome_onto_the_volume(pod):
    pod.start()

    assert_that(pod.calls[0], contains_string(f"agent-browser@{AGENT_BROWSER_VERSION}"))
    assert_that(pod.calls[1], equal_to("agent-browser install"))
    assert_that(pod.chromes(), equal_to(["chrome-159.0.1"]))
    assert_that(pod.marker(), equal_to("chrome-159.0.1"))
    assert_that((pod.home / ".agent-browser").resolve(), equal_to((pod.volume / "agent-browser").resolve()))
    assert_that((pod.bin / "agent-browser").exists(), equal_to(True))
    assert_that(pod.log, contains_string(f"ready: agent-browser {AGENT_BROWSER_VERSION}, chrome-159.0.1"))


def test_a_later_start_with_nothing_new_downloads_nothing_and_relinks(pod):
    pod.start()
    pod.start()

    assert_that(pod.calls, equal_to([]))
    assert_that((pod.bin / "agent-browser").exists(), equal_to(True))
    assert_that((pod.home / ".agent-browser").is_symlink(), equal_to(True))


def test_a_newer_stable_chrome_replaces_the_old_one(pod):
    pod.start(current_chrome="159.0.1")
    pod.start(current_chrome="160.0.2")

    assert_that(pod.calls, equal_to(["agent-browser install"]))
    assert_that(pod.chromes(), equal_to(["chrome-160.0.2"]))
    assert_that(pod.marker(), equal_to("chrome-160.0.2"))
    assert_that(pod.log, contains_string("replaced chrome-159.0.1 with chrome-160.0.2"))


def test_a_failed_update_keeps_the_installed_chrome(pod):
    pod.start(current_chrome="159.0.1")
    pod.start(current_chrome="160.0.2", FAKE_INSTALL_CUT_SHORT="1")

    assert_that(pod.chromes(), equal_to(["chrome-159.0.1"]))
    assert_that(pod.marker(), equal_to("chrome-159.0.1"))
    assert_that(pod.log, contains_string("Chrome update failed; keeping chrome-159.0.1"))


@pytest.mark.skipif(sys.platform != "linux", reason="the script finds a running Chrome through /proc")
def test_a_running_chrome_is_updated_at_the_next_start_instead(pod):
    pod.start(current_chrome="158.0.77")
    chrome = pod.home / ".agent-browser" / "browsers" / "chrome-158.0.77" / "chrome"
    # A process whose command line names that Chrome, as a launched browser's does.
    running = subprocess.Popen([str(chrome), "30"], executable=shutil.which("sleep"))
    try:
        pod.start(current_chrome="160.0.2")
    finally:
        running.kill()
        running.wait()

    assert_that(pod.calls, equal_to([]))
    assert_that(pod.chromes(), equal_to(["chrome-158.0.77"]))
    assert_that(pod.log, contains_string("chrome-158.0.77 is running"))


def test_an_install_cut_short_is_removed_and_installed_again(pod):
    pod.start()
    # A pod killed mid-extraction: a `chrome` on the volume, but never recorded as finished.
    (pod.volume / "chrome-installed").unlink()
    pod.start()

    assert_that(pod.calls, equal_to(["agent-browser install"]))
    assert_that(pod.log, contains_string("removing chrome-159.0.1, not a finished install"))
    assert_that(pod.marker(), equal_to("chrome-159.0.1"))


def test_a_failed_chrome_install_leaves_no_partial_chrome_behind(pod):
    pod.start(FAKE_INSTALL_CUT_SHORT="1")

    assert_that(pod.chromes(), equal_to([]))
    assert_that(pod.marker(), equal_to(None))
    assert_that(pod.log, contains_string("Chrome install failed"))
    assert_that(pod.log, is_not(contains_string("ready")))


def test_an_install_that_leaves_a_chrome_that_does_not_run_is_not_recorded(pod):
    pod.start(FAKE_CHROME_BROKEN="1")

    assert_that(pod.chromes(), equal_to([]))
    assert_that(pod.marker(), equal_to(None))
    assert_that(pod.log, contains_string("Chrome install failed"))


def test_a_failed_agent_browser_install_stops_before_chrome(pod):
    pod.start(FAKE_NPM_FAILS="1")

    assert_that(
        pod.calls,
        equal_to(
            [f"npm install -g --prefix {pod.volume}/npm --no-audit --no-fund agent-browser@{AGENT_BROWSER_VERSION}"]
        ),
    )
    assert_that(pod.log, contains_string("agent-browser install failed"))
    assert_that((pod.bin / "agent-browser").exists(), equal_to(False))


def test_a_volume_without_room_installs_nothing(pod):
    pod.start(free_kib=716_799)

    assert_that(pod.calls, equal_to([]))
    assert_that(pod.chromes(), equal_to([]))
    assert_that(pod.log, contains_string("only 716799KiB free on the volume, 716800KiB needed; not installing"))


def test_the_chrome_being_replaced_counts_towards_the_room_an_update_needs(pod):
    pod.start(current_chrome="159.0.1")
    (pod.browsers / "chrome-159.0.1" / "padding").write_bytes(b"\0" * 400 * 1024)

    pod.start(current_chrome="160.0.2", free_kib=716_800 - 300)

    assert_that(pod.chromes(), equal_to(["chrome-160.0.2"]))
    assert_that(pod.log, contains_string("removing chrome-159.0.1 first: no room for two Chromes"))


def test_a_chrome_lookup_that_fails_keeps_the_installed_chrome(pod):
    pod.start()
    pod.start(current_chrome=None)

    assert_that(pod.calls, equal_to([]))
    assert_that(pod.chromes(), equal_to(["chrome-159.0.1"]))
    assert_that(pod.log, contains_string("could not look up the current Chrome; keeping chrome-159.0.1"))
