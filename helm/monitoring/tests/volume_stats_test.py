"""The volume-stats sidecar (files/volume_stats.py): what it serves for one platform volume,
and that the postgres chart's copy is the same file.

Usage: python volume_stats_test.py <repo root>
"""

import importlib.util
import os
import pathlib
import sys
import tempfile
import threading
import urllib.error
import urllib.request

ROOT = pathlib.Path(sys.argv[1])
SCRIPT = ROOT / "helm/monitoring/files/volume_stats.py"
COPIES = [ROOT / "helm/postgres/files/volume_stats.py"]


def load():
    spec = importlib.util.spec_from_file_location("volume_stats", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reports_the_file_systems_own_figures(vs):
    with tempfile.TemporaryDirectory() as path:
        fs = os.statvfs(path)
        text = vs.metrics_text(path, "data-postgres-app-0")
    size = fs.f_blocks * fs.f_frsize
    used = (fs.f_blocks - fs.f_bfree) * fs.f_frsize
    available = fs.f_bavail * fs.f_frsize
    assert f'platform_volume_size_bytes{{claim="data-postgres-app-0"}} {size}\n' in text, text
    assert f'platform_volume_used_bytes{{claim="data-postgres-app-0"}} {used}\n' in text, text
    assert f'platform_volume_available_bytes{{claim="data-postgres-app-0"}} {available}\n' in text, text
    for name in ("size", "used", "available"):
        assert f"# TYPE platform_volume_{name}_bytes gauge\n" in text, text


def test_leaves_out_a_volume_it_cannot_read(vs):
    assert vs.metrics_text("/nonexistent/af543", "data-x-0") == ""


def test_escapes_the_claim_label(vs):
    with tempfile.TemporaryDirectory() as path:
        text = vs.metrics_text(path, 'a"b\\c\nd')
    assert 'claim="a\\"b\\\\c\\nd"' in text, text


def test_serves_metrics_and_nothing_else(vs):
    with tempfile.TemporaryDirectory() as path:
        server = vs.make_server(0, path, "data-postgres-app-0")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as response:
                assert response.status == 200
                assert response.headers["Content-Type"].startswith("text/plain")
                assert b"platform_volume_size_bytes" in response.read()
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5)
                raise AssertionError("/ answered")
            except urllib.error.HTTPError as error:
                assert error.code == 404
        finally:
            server.shutdown()
            server.server_close()


def test_copies_match():
    for copy in COPIES:
        assert copy.read_bytes() == SCRIPT.read_bytes(), f"{copy} differs from {SCRIPT}"


failures = []
module = None
try:
    module = load()
except Exception as error:
    failures.append(f"load: {type(error).__name__}: {error}")
if module is not None:
    for test in (
        test_reports_the_file_systems_own_figures,
        test_leaves_out_a_volume_it_cannot_read,
        test_escapes_the_claim_label,
        test_serves_metrics_and_nothing_else,
    ):
        try:
            test(module)
        except Exception as error:
            failures.append(f"{test.__name__}: {type(error).__name__}: {error}")
try:
    test_copies_match()
except Exception as error:
    failures.append(f"test_copies_match: {type(error).__name__}: {error}")

if failures:
    print("volume-stats checks FAILED:")
    for failure in failures:
        print(f"  - {failure}")
    sys.exit(1)
print("volume-stats checks passed")
