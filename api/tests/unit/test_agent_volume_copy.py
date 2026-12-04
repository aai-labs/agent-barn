import os
import socket
import stat

import pytest

from api.scripts import agent_volume_copy as volume_copy


def _tree(root):
    (root / "workspace" / "notes").mkdir(parents=True)
    (root / "workspace" / "notes" / "a.md").write_text("first")
    (root / "state.db").write_bytes(b"\x00" * 4096)
    (root / "run.sh").write_text("#!/bin/sh\n")
    (root / "run.sh").chmod(0o755)
    (root / "latest").symlink_to("workspace/notes/a.md")
    os.utime(root / "state.db", (1_700_000_000, 1_700_000_000))


def _bind_socket(path):
    # A Unix socket path is limited to ~104 bytes; bind from inside the directory.
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    cwd = os.getcwd()
    os.chdir(path.parent)
    try:
        sock.bind(path.name)
    finally:
        os.chdir(cwd)
    return sock


def test_copy_reproduces_the_tree_and_reports_what_it_holds(tmp_path):
    source, dest = tmp_path / "s", tmp_path / "d"
    source.mkdir()
    dest.mkdir()
    _tree(source)

    summary = volume_copy.copy_volume(source, dest)

    assert volume_copy.manifest(dest) == volume_copy.manifest(source)
    assert (dest / "workspace" / "notes" / "a.md").read_text() == "first"
    assert stat.S_IMODE((dest / "run.sh").stat().st_mode) == 0o755
    assert os.readlink(dest / "latest") == "workspace/notes/a.md"
    assert (dest / "state.db").stat().st_mtime == 1_700_000_000
    assert summary == {"files": 3, "bytes": 4096 + len("first") + len("#!/bin/sh\n")}


def test_copy_clears_what_an_earlier_attempt_left_at_the_destination(tmp_path):
    source, dest = tmp_path / "s", tmp_path / "d"
    source.mkdir()
    (dest / "stale" / "deep").mkdir(parents=True)
    (dest / "stale" / "deep" / "old.txt").write_text("left over")
    (dest / "lost+found").mkdir()
    _tree(source)

    volume_copy.copy_volume(source, dest)

    assert not (dest / "stale").exists()
    assert volume_copy.manifest(dest) == volume_copy.manifest(source)


def test_copy_skips_unix_sockets(tmp_path):
    source, dest = tmp_path / "s", tmp_path / "d"
    (source / "runtime").mkdir(parents=True)
    dest.mkdir()
    sock = _bind_socket(source / "runtime" / "bu.sock")
    try:
        volume_copy.copy_volume(source, dest)
    finally:
        sock.close()

    assert (dest / "runtime").is_dir()
    assert not (dest / "runtime" / "bu.sock").exists()


def test_verify_fails_when_the_copy_does_not_match(tmp_path):
    source, dest = tmp_path / "s", tmp_path / "d"
    source.mkdir()
    dest.mkdir()
    _tree(source)
    volume_copy.copy_volume(source, dest)
    (dest / "workspace" / "notes" / "a.md").write_text("changed")

    with pytest.raises(volume_copy.CopyMismatch, match="workspace/notes/a.md"):
        volume_copy.verify(source, dest)


def test_measure_counts_regular_file_bytes(tmp_path):
    _tree(tmp_path)

    assert volume_copy.measure(tmp_path) == {"files": 3, "bytes": 4096 + len("first") + len("#!/bin/sh\n")}
