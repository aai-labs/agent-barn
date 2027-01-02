"""The restore point Job writing archives into Garage and reading them back, against a fake S3."""

import hashlib
import io
import os
import socket
import tarfile
import threading
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_item, is_not

from api.domains.agents import restore_point_job
from api.domains.agents.restore_point_job import (
    ARCHIVE_NAME,
    ENV_ARCHIVE,
    ENV_ARCHIVE_CONTENT_BYTES,
    ENV_ARCHIVE_FORMAT,
    ENV_ARCHIVE_LIMITED_BY,
    ENV_ARCHIVE_OBJECT,
    ENV_ARCHIVE_SHA256,
    ENV_BACKUP_OBJECT,
    ENV_DEST_OBJECT,
    ENV_FIT_CHECK,
    ENV_MAX_ARCHIVE_BYTES,
    ENV_MODE,
    ENV_RUNTIME,
    ENV_S3_ACCESS_KEY_ID,
    ENV_S3_BUCKET,
    ENV_S3_ENDPOINT,
    ENV_S3_SECRET_ACCESS_KEY,
    ENV_SOURCE,
    ENV_TARGET,
    EXIT_BACKUP_FAILED,
    EXIT_RESTORE_FAILED,
    EXIT_RESTORE_TOO_LARGE,
    FIT_CHECK_SKIPPED,
    FORMAT_TAR_GZ,
    FORMAT_TAR_ZST,
    LIMITED_BY_GARAGE,
    MODE_CAPTURE,
    MODE_RESTORE,
    MODE_TRANSFER,
    STORAGE_LIMIT_MESSAGE,
    ArchiveValidationError,
    StorageLimitError,
    apply_object,
    capture_to_object,
    main,
    transfer_to_object,
    wait_for_garage,
)

BUCKET = "agent-restore-points-test"


def _client_error(code: str, status: int, message: str = "") -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": status}},
        "operation",
    )


class FakeS3:
    """Enough of S3 for one bucket: multipart uploads, reads and conditional reads."""

    def __init__(self, *, quota: int | None = None) -> None:
        self.objects: dict[str, bytes] = {}
        self.etags: dict[str, str] = {}
        self.metadata: dict[str, dict[str, str]] = {}
        self.uploads: dict[str, dict[int, bytes]] = {}
        self.upload_metadata: dict[str, dict[str, str]] = {}
        self.aborted: list[str] = []
        self.quota = quota
        self.reads = 0

    def create_multipart_upload(self, *, Bucket, Key, Metadata=None):
        upload_id = f"upload-{len(self.uploads) + 1}"
        self.uploads[upload_id] = {}
        self.upload_metadata[upload_id] = dict(Metadata or {})
        return {"UploadId": upload_id}

    def upload_part(self, *, Bucket, Key, UploadId, PartNumber, Body):
        self.uploads[UploadId][PartNumber] = Body
        return {"ETag": f'"part-{PartNumber}"'}

    def complete_multipart_upload(self, *, Bucket, Key, UploadId, MultipartUpload):
        parts = self.uploads.pop(UploadId)
        data = b"".join(parts[n] for n in sorted(parts))
        if self.quota is not None and len(data) > self.quota:
            raise _client_error("AccessDenied", 403, "Forbidden: Bucket size quota is reached")
        self.put(Key, data, self.upload_metadata.pop(UploadId))
        return {"ETag": self.etags[Key]}

    def abort_multipart_upload(self, *, Bucket, Key, UploadId):
        if UploadId not in self.uploads:
            raise _client_error("NoSuchUpload", 404)
        del self.uploads[UploadId]
        self.aborted.append(Key)

    def put(self, key: str, data: bytes, metadata: dict[str, str] | None = None) -> None:
        self.objects[key] = data
        self.etags[key] = f'"{hashlib.md5(data).hexdigest()}"'
        self.metadata[key] = metadata or {}

    def _check(self, Key, IfMatch):
        if Key not in self.objects:
            raise _client_error("NoSuchKey", 404)
        if IfMatch is not None and IfMatch != self.etags[Key]:
            raise _client_error("PreconditionFailed", 412, "At least one of the preconditions failed")

    def head_object(self, *, Bucket, Key, IfMatch=None):
        self._check(Key, IfMatch)
        return {"ContentLength": len(self.objects[Key]), "ETag": self.etags[Key], "Metadata": self.metadata[Key]}

    def get_object(self, *, Bucket, Key, IfMatch=None):
        self._check(Key, IfMatch)
        self.reads += 1
        return {"Body": io.BytesIO(self.objects[Key]), "ETag": self.etags[Key], "Metadata": self.metadata[Key]}


def _write(root: Path, rel: str, content: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def _volume(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _write(root, "workspace/notes.md", "kept")
    _write(root, "memories/MEMORY.md", "remembered")
    _write(root, ".env", "SECRET=1")
    return root


def _tree(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): path.read_text() for path in sorted(root.rglob("*")) if path.is_file()}


def _gzip_archive(source: Path) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path in sorted(source.rglob("*")):
            tar.add(path, arcname=path.relative_to(source).as_posix(), recursive=False)
    return buffer.getvalue()


def test_a_capture_streams_a_zstd_archive_and_reports_its_checksum(tmp_path):
    s3 = FakeS3()
    source = _volume(tmp_path / "source")

    manifest = capture_to_object(source, "hermes", s3, BUCKET, "rp/archive.tar.zst", max_bytes=10**9)

    stored = s3.objects["rp/archive.tar.zst"]
    assert_that(
        manifest,
        has_entries(
            bytes=len(stored),
            file_count=2,
            object_key="rp/archive.tar.zst",
            format=FORMAT_TAR_ZST,
            sha256=hashlib.sha256(stored).hexdigest(),
        ),
    )
    with tarfile.open(fileobj=io.BytesIO(stored), mode="r|zst") as tar:
        names = [member.name for member in tar]
    assert_that(names, is_not(has_item(".env")))


def test_a_capture_past_its_byte_budget_stops_and_keeps_nothing(tmp_path):
    s3 = FakeS3()
    source = tmp_path / "source"
    source.mkdir()
    (source / "big.bin").write_bytes(os.urandom(64 * 1024))

    with pytest.raises(StorageLimitError, match="storage limit"):
        capture_to_object(source, "hermes", s3, BUCKET, "rp/archive.tar.zst", max_bytes=1024)

    assert_that(s3.objects, equal_to({}))
    assert_that(s3.aborted, equal_to(["rp/archive.tar.zst"]))


@pytest.mark.parametrize(
    ("limited_by", "reason"), [("", "raise RESTORE_POINT_MAX_BYTES_PER_AGENT"), (LIMITED_BY_GARAGE, "free space")]
)
def test_a_capture_stopped_by_its_budget_says_whose_limit_it_was(tmp_path, monkeypatch, capsys, limited_by, reason):
    source = tmp_path / "source"
    source.mkdir()
    (source / "big.bin").write_bytes(os.urandom(64 * 1024))
    _job_env(
        monkeypatch,
        FakeS3(),
        {
            ENV_MODE: MODE_CAPTURE,
            ENV_SOURCE: str(source),
            ENV_DEST_OBJECT: "rp/archive",
            ENV_MAX_ARCHIVE_BYTES: "1024",
            ENV_ARCHIVE_LIMITED_BY: limited_by,
        },
    )

    with pytest.raises(SystemExit):
        main()

    assert_that(capsys.readouterr().err, contains_string(reason))


def test_a_volume_is_not_wiped_when_garage_drops_out_after_the_check(tmp_path, monkeypatch):
    s3 = FakeS3()
    capture_to_object(_volume(tmp_path / "source"), "hermes", s3, BUCKET, "rp/archive", max_bytes=10**9)
    target = tmp_path / "target"
    target.mkdir()
    _write(target, "workspace/notes.md", "current")
    read = s3.get_object

    def only_the_check(**kwargs):
        if s3.reads:
            raise _client_error("ServiceUnavailable", 503)
        return read(**kwargs)

    monkeypatch.setattr(s3, "get_object", only_the_check)

    with pytest.raises(ArchiveValidationError):
        apply_object(s3, BUCKET, "rp/archive", FORMAT_TAR_ZST, "", target)

    assert_that(_tree(target), equal_to({"workspace/notes.md": "current"}))


def test_a_capture_garage_refuses_over_quota_reports_the_storage_limit(tmp_path):
    s3 = FakeS3(quota=10)
    source = _volume(tmp_path / "source")

    with pytest.raises(StorageLimitError):
        capture_to_object(source, "hermes", s3, BUCKET, "rp/archive.tar.zst", max_bytes=10**9)

    assert_that(s3.objects, equal_to({}))


@pytest.mark.parametrize("archive_format", [FORMAT_TAR_ZST, FORMAT_TAR_GZ])
def test_an_archive_in_garage_replaces_the_volume(tmp_path, archive_format):
    s3 = FakeS3()
    source = _volume(tmp_path / "source")
    if archive_format == FORMAT_TAR_ZST:
        sha256 = capture_to_object(source, "hermes", s3, BUCKET, "rp/archive", max_bytes=10**9)["sha256"]
    else:
        data = _gzip_archive(source)
        s3.put("rp/archive", data)
        sha256 = hashlib.sha256(data).hexdigest()
    target = tmp_path / "target"
    target.mkdir()
    _write(target, "workspace/notes.md", "changed since")
    _write(target, "workspace/new.md", "written after the capture")

    apply_object(s3, BUCKET, "rp/archive", archive_format, sha256, target)

    expected = _tree(source)
    if archive_format == FORMAT_TAR_ZST:
        expected.pop(".env")
    assert_that(_tree(target), equal_to(expected))
    assert_that(s3.reads, equal_to(2))


def test_an_archive_that_does_not_match_its_checksum_is_refused_before_the_wipe(tmp_path):
    s3 = FakeS3()
    capture_to_object(_volume(tmp_path / "source"), "hermes", s3, BUCKET, "rp/archive", max_bytes=10**9)
    target = tmp_path / "target"
    target.mkdir()
    _write(target, "workspace/notes.md", "current")

    with pytest.raises(ArchiveValidationError, match="checksum"):
        apply_object(s3, BUCKET, "rp/archive", FORMAT_TAR_ZST, "0" * 64, target)

    assert_that(_tree(target), equal_to({"workspace/notes.md": "current"}))


def test_an_archive_replaced_after_its_check_is_refused_before_the_wipe(tmp_path, monkeypatch):
    s3 = FakeS3()
    capture_to_object(_volume(tmp_path / "source"), "hermes", s3, BUCKET, "rp/archive", max_bytes=10**9)
    target = tmp_path / "target"
    target.mkdir()
    _write(target, "workspace/notes.md", "current")
    checked = restore_point_job.validate_object

    def check_then_replace(*args, **kwargs):
        etag = checked(*args, **kwargs)
        s3.put("rp/archive", b"something else")
        return etag

    monkeypatch.setattr(restore_point_job, "validate_object", check_then_replace)

    with pytest.raises(ArchiveValidationError, match="changed"):
        apply_object(s3, BUCKET, "rp/archive", FORMAT_TAR_ZST, "", target)

    assert_that(_tree(target), equal_to({"workspace/notes.md": "current"}))


def _job_env(monkeypatch, s3: FakeS3, env: dict[str, str]) -> None:
    monkeypatch.setattr(restore_point_job, "garage_s3_client", lambda *args, **kwargs: s3)
    monkeypatch.setattr(restore_point_job, "wait_for_garage", lambda endpoint: None)
    for name, value in {
        ENV_S3_ENDPOINT: "http://garage:3900",
        ENV_S3_BUCKET: BUCKET,
        ENV_S3_ACCESS_KEY_ID: "GKjob",
        ENV_S3_SECRET_ACCESS_KEY: "secret",
        ENV_RUNTIME: "hermes",
        **env,
    }.items():
        monkeypatch.setenv(name, value)


def _refused_port() -> socket.socket:
    """A socket bound to a port that refuses connections until it listens."""
    bound = socket.socket()
    bound.bind(("127.0.0.1", 0))
    return bound


def test_a_job_waits_until_garage_accepts_connections(monkeypatch):
    monkeypatch.setattr(restore_point_job, "_GARAGE_RETRY_SECONDS", 0.02)
    attempts = []
    connect = socket.create_connection

    def recorded(*args, **kwargs):
        try:
            connection = connect(*args, **kwargs)
        except ConnectionRefusedError:
            attempts.append("refused")
            raise
        attempts.append("accepted")
        return connection

    monkeypatch.setattr(socket, "create_connection", recorded)
    with _refused_port() as garage:
        opening = threading.Timer(0.2, garage.listen)
        opening.start()

        wait_for_garage(f"http://127.0.0.1:{garage.getsockname()[1]}")

        opening.join()
        assert_that((attempts[0], attempts[-1]), equal_to(("refused", "accepted")))


def test_a_job_stops_waiting_for_a_garage_that_never_answers(monkeypatch):
    monkeypatch.setattr(restore_point_job, "GARAGE_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(restore_point_job, "_GARAGE_RETRY_SECONDS", 0.02)
    with _refused_port() as garage:
        wait_for_garage(f"http://127.0.0.1:{garage.getsockname()[1]}")


@pytest.mark.parametrize("mode", [MODE_CAPTURE, MODE_RESTORE])
def test_a_job_waits_for_garage_before_it_does_anything_else(tmp_path, monkeypatch, mode):
    _job_env(monkeypatch, FakeS3(), {ENV_MODE: mode, ENV_SOURCE: str(tmp_path), ENV_TARGET: str(tmp_path)})

    class WaitedError(Exception):
        pass

    def wait(endpoint):
        raise WaitedError(endpoint)

    monkeypatch.setattr(restore_point_job, "wait_for_garage", wait)

    with pytest.raises(WaitedError, match="http://garage:3900"):
        main()


def test_a_restore_job_copies_the_volume_aside_into_garage_first(tmp_path, monkeypatch, capsys):
    s3 = FakeS3()
    source = _volume(tmp_path / "source")
    sha256 = capture_to_object(source, "hermes", s3, BUCKET, "old/archive", max_bytes=10**9)["sha256"]
    target = tmp_path / "target"
    target.mkdir()
    _write(target, "workspace/notes.md", "before the restore")
    _job_env(
        monkeypatch,
        s3,
        {
            ENV_MODE: MODE_RESTORE,
            ENV_TARGET: str(target),
            ENV_BACKUP_OBJECT: "backup/archive",
            ENV_MAX_ARCHIVE_BYTES: str(10**9),
            ENV_ARCHIVE_OBJECT: "old/archive",
            ENV_ARCHIVE_FORMAT: FORMAT_TAR_ZST,
            ENV_ARCHIVE_SHA256: sha256,
        },
    )

    main()

    assert_that(capsys.readouterr().out, contains_string('"object_key": "backup/archive"'))
    with tarfile.open(fileobj=io.BytesIO(s3.objects["backup/archive"]), mode="r|zst") as tar:
        backed_up = {}
        for member in tar:
            stream = tar.extractfile(member)
            if stream is not None:
                backed_up[member.name] = stream.read().decode()
    assert_that(backed_up, equal_to({"workspace/notes.md": "before the restore"}))
    assert_that(_tree(target)["workspace/notes.md"], equal_to("kept"))


def test_a_safety_copy_over_budget_fails_the_backup_phase_and_leaves_the_volume(tmp_path, monkeypatch, capsys):
    s3 = FakeS3()
    capture_to_object(_volume(tmp_path / "source"), "hermes", s3, BUCKET, "old/archive", max_bytes=10**9)
    target = tmp_path / "target"
    target.mkdir()
    (target / "big.bin").write_bytes(os.urandom(64 * 1024))
    _job_env(
        monkeypatch,
        s3,
        {
            ENV_MODE: MODE_RESTORE,
            ENV_TARGET: str(target),
            ENV_BACKUP_OBJECT: "backup/archive",
            ENV_MAX_ARCHIVE_BYTES: "1024",
            ENV_ARCHIVE_OBJECT: "old/archive",
            ENV_ARCHIVE_FORMAT: FORMAT_TAR_ZST,
        },
    )

    with pytest.raises(SystemExit) as exited:
        main()

    assert_that(exited.value.code, equal_to(EXIT_BACKUP_FAILED))
    assert_that(capsys.readouterr().err, contains_string(STORAGE_LIMIT_MESSAGE))
    assert_that(sorted(p.name for p in target.iterdir()), equal_to(["big.bin"]))


def test_a_missing_archive_fails_the_restore_phase(tmp_path, monkeypatch):
    s3 = FakeS3()
    target = tmp_path / "target"
    target.mkdir()
    _write(target, "workspace/notes.md", "current")
    _job_env(
        monkeypatch,
        s3,
        {
            ENV_MODE: MODE_RESTORE,
            ENV_TARGET: str(target),
            ENV_ARCHIVE_OBJECT: "gone/archive",
            ENV_ARCHIVE_FORMAT: FORMAT_TAR_ZST,
        },
    )

    with pytest.raises(SystemExit) as exited:
        main()

    assert_that(exited.value.code, equal_to(EXIT_RESTORE_FAILED))
    assert_that(_tree(target), equal_to({"workspace/notes.md": "current"}))


def test_a_capture_records_the_volumes_owner_and_what_its_files_take(tmp_path):
    s3 = FakeS3()
    source = _volume(tmp_path / "source")
    source.chmod(0o700)

    manifest = capture_to_object(source, "hermes", s3, BUCKET, "rp/archive", max_bytes=10**9)

    assert_that(
        s3.metadata["rp/archive"],
        equal_to(
            {
                "owner-uid": str(source.stat().st_uid),
                "owner-gid": str(source.stat().st_gid),
                "owner-mode": str(0o700),
            }
        ),
    )
    assert_that(
        manifest,
        has_entries(owner_uid=source.stat().st_uid, owner_gid=source.stat().st_gid, owner_mode=0o700),
    )
    assert_that(
        manifest["content_bytes"],
        equal_to(restore_point_job.object_content_bytes(s3, BUCKET, "rp/archive", FORMAT_TAR_ZST)),
    )


def _chowns(monkeypatch) -> list[tuple[str, int, int]]:
    calls: list[tuple[str, int, int]] = []
    monkeypatch.setattr(restore_point_job.os, "lchown", lambda path, uid, gid: calls.append((str(path), uid, gid)))
    return calls


def _archive_owned_by(s3: FakeS3, tmp_path: Path, owner: tuple[int, int], mode: int) -> None:
    capture_to_object(_volume(tmp_path / "source"), "hermes", s3, BUCKET, "rp/archive", max_bytes=10**9)
    s3.metadata["rp/archive"] = {"owner-uid": str(owner[0]), "owner-gid": str(owner[1]), "owner-mode": str(mode)}


def test_a_restore_from_garage_onto_a_new_volume_gives_it_the_captured_volumes_owner(tmp_path, monkeypatch):
    s3 = FakeS3()
    _archive_owned_by(s3, tmp_path, (1000, 1000), 0o700)
    target = tmp_path / "new-volume"
    target.mkdir()
    (target / "lost+found").mkdir()
    chowns = _chowns(monkeypatch)

    apply_object(s3, BUCKET, "rp/archive", FORMAT_TAR_ZST, "", target)

    assert_that({(uid, gid) for _, uid, gid in chowns}, equal_to({(1000, 1000)}))
    assert_that(target.stat().st_mode & 0o777, equal_to(0o700))


def test_a_restore_from_garage_onto_a_volume_in_use_keeps_its_own_owner(tmp_path, monkeypatch):
    s3 = FakeS3()
    _archive_owned_by(s3, tmp_path, (1000, 1000), 0o700)
    target = tmp_path / "target"
    target.mkdir()
    target.chmod(0o750)
    _write(target, "workspace/notes.md", "current")
    owner = (target.stat().st_uid, target.stat().st_gid)
    chowns = _chowns(monkeypatch)

    apply_object(s3, BUCKET, "rp/archive", FORMAT_TAR_ZST, "", target)

    assert_that({(uid, gid) for _, uid, gid in chowns}, equal_to({owner}))
    assert_that(target.stat().st_mode & 0o777, equal_to(0o750))


def test_a_move_restoring_from_garage_takes_the_captured_owner_whatever_the_volume_holds(tmp_path, monkeypatch):
    s3 = FakeS3()
    _archive_owned_by(s3, tmp_path, (1000, 1000), 0o700)
    target = tmp_path / "half-written"
    target.mkdir()
    _write(target, "workspace/notes.md", "half")
    chowns = _chowns(monkeypatch)

    apply_object(s3, BUCKET, "rp/archive", FORMAT_TAR_ZST, "", target, recorded_owner=True)

    assert_that({(uid, gid) for _, uid, gid in chowns}, equal_to({(1000, 1000)}))


def _restore_from_garage(monkeypatch, s3: FakeS3, target: Path, **env: str) -> None:
    _job_env(
        monkeypatch,
        s3,
        {
            ENV_MODE: MODE_RESTORE,
            ENV_TARGET: str(target),
            ENV_BACKUP_OBJECT: "backup/archive",
            ENV_MAX_ARCHIVE_BYTES: str(10**9),
            ENV_ARCHIVE_OBJECT: "rp/archive",
            ENV_ARCHIVE_FORMAT: FORMAT_TAR_ZST,
            **env,
        },
    )


def _volume_holds(monkeypatch, capacity: int) -> None:
    monkeypatch.setattr(restore_point_job, "volume_capacity_bytes", lambda target: capacity)


def test_a_garage_archive_larger_than_its_recorded_fit_is_refused_before_any_backup(tmp_path, monkeypatch, capsys):
    s3 = FakeS3()
    content = capture_to_object(_volume(tmp_path / "source"), "hermes", s3, BUCKET, "rp/archive", max_bytes=10**9)[
        "content_bytes"
    ]
    target = tmp_path / "target"
    target.mkdir()
    _write(target, "workspace/notes.md", "current")
    _restore_from_garage(monkeypatch, s3, target, **{ENV_ARCHIVE_CONTENT_BYTES: str(content)})
    _volume_holds(monkeypatch, content - 1)
    reads = s3.reads

    with pytest.raises(SystemExit) as exited:
        main()

    assert_that(exited.value.code, equal_to(EXIT_RESTORE_TOO_LARGE))
    assert_that(capsys.readouterr().err, contains_string("the agent's storage holds"))
    # Judged from what the capture recorded, without reading the archive again.
    assert_that(s3.reads, equal_to(reads))
    assert_that(s3.objects, is_not(has_item("backup/archive")))
    assert_that(_tree(target), equal_to({"workspace/notes.md": "current"}))


def test_a_garage_archive_without_a_recorded_fit_is_measured_from_the_object(tmp_path, monkeypatch):
    s3 = FakeS3()
    data = _gzip_archive(_volume(tmp_path / "source"))
    s3.put("rp/archive", data)
    target = tmp_path / "target"
    target.mkdir()
    _write(target, "workspace/notes.md", "current")
    _restore_from_garage(monkeypatch, s3, target, **{ENV_ARCHIVE_FORMAT: FORMAT_TAR_GZ})
    _volume_holds(monkeypatch, 1)

    with pytest.raises(SystemExit) as exited:
        main()

    assert_that(exited.value.code, equal_to(EXIT_RESTORE_TOO_LARGE))
    assert_that(_tree(target), equal_to({"workspace/notes.md": "current"}))


def test_a_garage_archive_restores_without_judging_the_fit_when_told_to(tmp_path, monkeypatch):
    s3 = FakeS3()
    capture_to_object(_volume(tmp_path / "source"), "hermes", s3, BUCKET, "rp/archive", max_bytes=10**9)
    target = tmp_path / "target"
    target.mkdir()
    _restore_from_garage(monkeypatch, s3, target, **{ENV_FIT_CHECK: FIT_CHECK_SKIPPED})
    _volume_holds(monkeypatch, 1)

    main()

    assert_that(_tree(target)["workspace/notes.md"], equal_to("kept"))


def _volume_archive(root: Path, content: bytes) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / ARCHIVE_NAME).write_bytes(content)
    return root


def test_a_transfer_copies_the_volume_archive_unchanged_and_reports_its_checksum(tmp_path):
    s3 = FakeS3()
    archive = _gzip_archive(_volume(tmp_path / "agent"))
    archive_dir = _volume_archive(tmp_path / "archive", archive)

    manifest = transfer_to_object(archive_dir, s3, BUCKET, "rp/archive.tar.gz", max_bytes=10**9)

    assert_that(s3.objects["rp/archive.tar.gz"], equal_to(archive))
    assert_that(
        manifest,
        equal_to(
            {
                "bytes": len(archive),
                "object_key": "rp/archive.tar.gz",
                "format": FORMAT_TAR_GZ,
                "sha256": hashlib.sha256(archive).hexdigest(),
            }
        ),
    )
    assert_that(s3.reads, equal_to(1))


def test_a_transfer_keeps_the_owner_its_capture_recorded_for_a_restore_onto_a_new_volume(tmp_path, monkeypatch):
    s3 = FakeS3()
    archive_dir = _volume_archive(tmp_path / "archive", _gzip_archive(_volume(tmp_path / "agent")))
    (archive_dir / "manifest.json").write_text('{"owner_uid": 1000, "owner_gid": 1000, "owner_mode": 448}')

    transfer_to_object(archive_dir, s3, BUCKET, "rp/archive.tar.gz", max_bytes=10**9)

    assert_that(
        s3.metadata["rp/archive.tar.gz"], equal_to({"owner-uid": "1000", "owner-gid": "1000", "owner-mode": "448"})
    )
    target = tmp_path / "new-volume"
    target.mkdir()
    chowns = _chowns(monkeypatch)
    apply_object(s3, BUCKET, "rp/archive.tar.gz", FORMAT_TAR_GZ, "", target)
    assert_that({(uid, gid) for _, uid, gid in chowns}, equal_to({(1000, 1000)}))
    assert_that(target.stat().st_mode & 0o777, equal_to(0o700))


def test_a_transfer_past_its_byte_budget_keeps_nothing(tmp_path):
    s3 = FakeS3()
    archive_dir = _volume_archive(tmp_path / "archive", os.urandom(64 * 1024))

    with pytest.raises(StorageLimitError):
        transfer_to_object(archive_dir, s3, BUCKET, "rp/archive.tar.gz", max_bytes=1024)

    assert_that(s3.objects, equal_to({}))


def test_a_transfer_garage_refuses_over_quota_reports_the_storage_limit(tmp_path):
    s3 = FakeS3(quota=10)
    archive_dir = _volume_archive(tmp_path / "archive", b"x" * 100)

    with pytest.raises(StorageLimitError):
        transfer_to_object(archive_dir, s3, BUCKET, "rp/archive.tar.gz", max_bytes=10**9)


def test_a_transfer_without_an_archive_on_the_volume_is_refused(tmp_path):
    with pytest.raises(ArchiveValidationError, match="no longer on its volume"):
        transfer_to_object(tmp_path, FakeS3(), BUCKET, "rp/archive.tar.gz", max_bytes=10**9)


def test_a_copy_that_reads_back_differently_is_refused(tmp_path, monkeypatch):
    s3 = FakeS3()
    archive_dir = _volume_archive(tmp_path / "archive", b"the archive")
    monkeypatch.setattr(s3, "get_object", lambda **kwargs: {"Body": io.BytesIO(b"something else")})

    with pytest.raises(ArchiveValidationError, match="does not match"):
        transfer_to_object(archive_dir, s3, BUCKET, "rp/archive.tar.gz", max_bytes=10**9)


def test_a_transfer_job_prints_the_manifest_of_its_copy(tmp_path, monkeypatch, capsys):
    s3 = FakeS3()
    archive_dir = _volume_archive(tmp_path / "archive", b"the archive")
    _job_env(
        monkeypatch,
        s3,
        {
            ENV_MODE: MODE_TRANSFER,
            ENV_ARCHIVE: str(archive_dir),
            ENV_DEST_OBJECT: "rp/archive.tar.gz",
            ENV_MAX_ARCHIVE_BYTES: str(10**9),
        },
    )

    main()

    out = capsys.readouterr().out
    assert_that(out, contains_string('"object_key": "rp/archive.tar.gz"'))
    assert_that(out, contains_string(hashlib.sha256(b"the archive").hexdigest()))


def test_a_transfer_job_without_its_archive_fails_with_the_reason(tmp_path, monkeypatch, capsys):
    _job_env(
        monkeypatch,
        FakeS3(),
        {
            ENV_MODE: MODE_TRANSFER,
            ENV_ARCHIVE: str(tmp_path),
            ENV_DEST_OBJECT: "rp/archive.tar.gz",
            ENV_MAX_ARCHIVE_BYTES: str(10**9),
        },
    )

    with pytest.raises(SystemExit) as exited:
        main()

    assert_that(exited.value.code, equal_to(1))
    assert_that(capsys.readouterr().err, contains_string("no longer on its volume"))
