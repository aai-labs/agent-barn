import errno
import hashlib
import json
import ntpath
import os
import posixpath
import re
import shutil
import socket
import stat
import sys
import tarfile
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from botocore.exceptions import ClientError

from api.infrastructure.s3.connection import garage_s3_client
from api.infrastructure.s3.multipart import ByteBudgetExceeded, MultipartWriter

ARCHIVE_NAME = "archive.tar.gz"
MANIFEST_NAME = "manifest.json"

# How an archive is compressed. Archives in Garage are zstd; those on PVCs, and
# PVC archives copied into Garage unchanged, are gzip.
FORMAT_TAR_GZ = "TAR_GZ"
FORMAT_TAR_ZST = "TAR_ZST"
_READ_MODES: dict[str, Literal["r|gz", "r|zst"]] = {FORMAT_TAR_GZ: "r|gz", FORMAT_TAR_ZST: "r|zst"}

MODE_CAPTURE = "capture"
MODE_RESTORE = "restore"
# Copy a volume's archive into Garage unchanged, for a restore point stored before Garage.
MODE_TRANSFER = "transfer"

RUNTIME_HERMES = "hermes"
RUNTIME_OPENCLAW = "openclaw"

ENV_MODE = "RESTORE_POINT_MODE"
ENV_RUNTIME = "RESTORE_POINT_RUNTIME"
ENV_SOURCE = "RESTORE_POINT_SOURCE"
ENV_DEST = "RESTORE_POINT_DEST"
ENV_TARGET = "RESTORE_POINT_TARGET"
ENV_BACKUP = "RESTORE_POINT_BACKUP"
ENV_ARCHIVE = "RESTORE_POINT_ARCHIVE"
# Set to OWNER_RECORDED, the restored files take the owner and permissions the captured volume
# had, whatever the volume holds now. A storage move's restore sets it: its volume is new, or one
# an earlier attempt half wrote before it could set them.
ENV_OWNER = "RESTORE_POINT_OWNER"
OWNER_RECORDED = "recorded"
# A managed update's rollback restores the backup it took of this same volume minutes earlier, so
# it is never judged too large: the measure counts each link as a block and every file in whole
# blocks, and could refuse a nearly full volume its own files. Every other restore is judged.
ENV_FIT_CHECK = "RESTORE_POINT_FIT_CHECK"
FIT_CHECK_SKIPPED = "skip"

# Archives in Garage. The Job reaches its Agent's bucket with a key of its own,
# delivered through a Secret the Job owns.
ENV_S3_ENDPOINT = "RESTORE_POINT_S3_ENDPOINT"
ENV_S3_BUCKET = "RESTORE_POINT_S3_BUCKET"
ENV_S3_ACCESS_KEY_ID = "RESTORE_POINT_S3_ACCESS_KEY_ID"
ENV_S3_SECRET_ACCESS_KEY = "RESTORE_POINT_S3_SECRET_ACCESS_KEY"
# Capture into this object, writing at most ENV_MAX_ARCHIVE_BYTES.
ENV_DEST_OBJECT = "RESTORE_POINT_DEST_OBJECT"
ENV_MAX_ARCHIVE_BYTES = "RESTORE_POINT_MAX_ARCHIVE_BYTES"
# Set to LIMITED_BY_GARAGE when Garage's free space set that maximum, so an archive past it is
# not blamed on the Agent's own limit.
ENV_ARCHIVE_LIMITED_BY = "RESTORE_POINT_ARCHIVE_LIMITED_BY"
LIMITED_BY_GARAGE = "garage"
# Restore: the safety copy goes to this object, and the archive is read from that one.
ENV_BACKUP_OBJECT = "RESTORE_POINT_BACKUP_OBJECT"
ENV_ARCHIVE_OBJECT = "RESTORE_POINT_ARCHIVE_OBJECT"
ENV_ARCHIVE_FORMAT = "RESTORE_POINT_ARCHIVE_FORMAT"
ENV_ARCHIVE_SHA256 = "RESTORE_POINT_ARCHIVE_SHA256"
# What the archive in Garage takes once extracted, as its capture measured it. Without it the
# fit check reads the whole object once more to measure it.
ENV_ARCHIVE_CONTENT_BYTES = "RESTORE_POINT_ARCHIVE_CONTENT_BYTES"
# An archive in Garage keeps the owner and permissions of the volume it was captured from in
# its object metadata, as a volume's archive keeps them in its manifest.
OBJECT_OWNER_UID = "owner-uid"
OBJECT_OWNER_GID = "owner-gid"
OBJECT_OWNER_MODE = "owner-mode"

SIZE_SETTING_NAME = "RESTORE_POINT_SIZE"
STORAGE_LIMIT_SETTING_NAME = "RESTORE_POINT_MAX_BYTES_PER_AGENT"
STORAGE_LIMIT_MESSAGE = (
    "This Agent's restore points have reached their storage limit. Delete older restore points, "
    f"or raise {STORAGE_LIMIT_SETTING_NAME}."
)
GARAGE_SPACE_MESSAGE = (
    "Restore point storage does not have enough free space for this archive. Delete older restore points, "
    "or ask a platform administrator to add storage."
)

EXIT_BACKUP_FAILED = 2
EXIT_RESTORE_FAILED = 3
# The archive's files would not fit the volume they were to be restored onto. Checked before
# anything else runs, so the volume and any safety copy are untouched.
EXIT_RESTORE_TOO_LARGE = 4

# How long a Job waits for Garage to accept a connection before it starts.
GARAGE_WAIT_SECONDS = 60
_GARAGE_CONNECT_SECONDS = 5
_GARAGE_RETRY_SECONDS = 1

_GIB = 1024**3

_READ_CHUNK_BYTES = 1024 * 1024

# The block size ext4 and xfs give a volume this size by default.
CONTENT_BLOCK_BYTES = 4096

HERMES_EXCLUDED = (
    ".cache",
    ".config/aai-cli",
    ".env",
    "SOUL.md",
    "config.yaml",
    "plugins",
    "agentbarn-messages.sqlite3",
    "workspace/skills",
    "workspace/IDENTITY.md",
    "workspace/AGENTS.md",
    "workspace/TOOLS.md",
    "workspace/BOOT.md",
    "workspace/HEARTBEAT.md",
)

TASKS_IN_FLIGHT = ("agentbarn-tasks-in-flight.json", "agentbarn-tasks-unfinished.json")

HERMES_BOT_PROFILE = re.compile(r"^profiles/[^/]+/(.+)$")
HERMES_BOT_EXCLUDED = (
    ".cache",
    ".config/aai-cli",
    ".env",
    "SOUL.md",
    "AGENTS.md",
    "IDENTITY.md",
    "TOOLS.md",
    "BOOT.md",
    "HEARTBEAT.md",
    "config.yaml",
    "plugins",
    "skills",
)

OPENCLAW_EXCLUDED = (
    # aai-cli's encrypted secret store and its key live here (Hermes keeps them under
    # .config/aai-cli); the boot script rewrites both from the agent's credentials.
    "aai-cli",
    # agent-browser and Chrome for Testing (~440MB), which an Agent with Browser on
    # installs again at its next start.
    "browser",
    "local-plugins",
    "openclaw.json",
    "agentbarn-messages.sqlite3",
    "workspace/skills",
    "workspace/AGENTS.md",
    "workspace/BOOT.md",
    "workspace/BOOTSTRAP.md",
    "workspace/HEARTBEAT.md",
    "workspace/IDENTITY.md",
    "workspace/SOUL.md",
    "workspace/TOOLS.md",
)

OPENCLAW_BOT_WORKSPACE = re.compile(r"^workspace-[^/]+/(.+)$")
OPENCLAW_BOT_WORKSPACE_EXCLUDED = (
    "skills",
    "AGENTS.md",
    "BOOT.md",
    "BOOTSTRAP.md",
    "HEARTBEAT.md",
    "IDENTITY.md",
    "SOUL.md",
    "TOOLS.md",
)
OPENCLAW_BOT_HOME = re.compile(r"^bots/[^/]+/(.+)$")
OPENCLAW_BOT_HOME_EXCLUDED = (".config", ".local", "aai-cli")


class ArchiveValidationError(Exception):
    pass


class ArchiveTooLargeError(Exception):
    """The archive's files take more than the volume they would be restored onto holds."""


class DestinationFullError(Exception):
    pass


class StorageLimitError(Exception):
    """The archive would not fit in what the Agent may store in Garage."""


def _matches_prefix(rel_path: str, prefixes: tuple[str, ...]) -> bool:
    return any(rel_path == prefix or rel_path.startswith(prefix + "/") for prefix in prefixes)


def is_excluded(rel_path: str, runtime: str) -> bool:
    bot_file = HERMES_BOT_PROFILE.match(rel_path)
    if (bot_file.group(1) if bot_file else rel_path) in TASKS_IN_FLIGHT:
        return True
    if runtime != RUNTIME_HERMES:
        for pattern, excluded in (
            (OPENCLAW_BOT_WORKSPACE, OPENCLAW_BOT_WORKSPACE_EXCLUDED),
            (OPENCLAW_BOT_HOME, OPENCLAW_BOT_HOME_EXCLUDED),
        ):
            if bot_file := pattern.match(rel_path):
                return _matches_prefix(bot_file.group(1), excluded)
        return _matches_prefix(rel_path, OPENCLAW_EXCLUDED)
    path, excluded = (bot_file.group(1), HERMES_BOT_EXCLUDED) if bot_file else (rel_path, HERMES_EXCLUDED)
    return path.startswith(".env_") or _matches_prefix(path, excluded)


def _walk_included_files(root: Path, runtime: str):
    for dir_path, dir_names, file_names in os.walk(root, followlinks=False):
        current = Path(dir_path)
        rel_dir = current.relative_to(root).as_posix()
        prefix = "" if rel_dir == "." else rel_dir + "/"
        dir_names[:] = sorted(d for d in dir_names if not is_excluded(prefix + d, runtime))
        for file_name in sorted(file_names):
            rel_path = prefix + file_name
            if not is_excluded(rel_path, runtime):
                yield current / file_name, rel_path


class _ExactSizeReader:
    """Reads exactly `size` bytes from a file the running Agent may still be writing.

    The tar header has already promised `size` bytes by the time the data is read, so a
    file that shrank is padded with zeros instead of leaving a short member that breaks
    the whole archive. A file that grew is cut at `size`.
    """

    def __init__(self, stream, size: int) -> None:
        self.stream = stream
        self.remaining = size
        self.shrank = False

    def read(self, size: int = -1) -> bytes:
        wanted = self.remaining if size < 0 else min(size, self.remaining)
        data = self.stream.read(wanted)
        if len(data) < wanted:
            self.shrank = True
            data += b"\0" * (wanted - len(data))
        self.remaining -= wanted
        return data


def _open_regular_file(path: Path):
    """Open a file found by the walk, or None if it is gone or no longer a regular file."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None
        raise
    stream = os.fdopen(fd, "rb")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        stream.close()
        return None
    return stream


def _whole_blocks(size: int) -> int:
    return -(-size // CONTENT_BLOCK_BYTES) * CONTENT_BLOCK_BYTES


def _parent_directories(rel_path: str) -> list[str]:
    parts = rel_path.split("/")[:-1]
    return ["/".join(parts[: depth + 1]) for depth in range(len(parts))]


def _add_tree(tar: tarfile.TarFile, source: Path, runtime: str) -> dict:
    """Archive what the runtime keeps of `source`, and count what a live capture met."""
    file_count = 0
    # Files that vanished (skipped) or shrank (changed) while a live capture read them.
    skipped = 0
    changed = 0
    # Entries no extraction could ever accept, such as a link pointing outside the volume.
    # They are left out of every capture, so they say nothing about the Agent writing.
    left_out = 0
    # What extracting the archive writes, counted the way a filesystem allocates it: each file
    # in whole blocks, each link and each directory a block. Moving an Agent to a smaller volume
    # reads it to tell whether the files fit; the archive's own size is compressed.
    content_bytes = 0
    directories: set[str] = set()
    for path, rel_path in _walk_included_files(source, runtime):
        try:
            info = tar.gettarinfo(path, arcname=rel_path)
        except FileNotFoundError:
            skipped += 1
            continue
        try:
            tarfile.data_filter(info, "")
        except tarfile.FilterError:
            left_out += 1
            continue
        if info.isreg():
            stream = _open_regular_file(path)
            if stream is None:
                skipped += 1
                continue
            with stream:
                info.size = os.fstat(stream.fileno()).st_size
                reader = _ExactSizeReader(stream, info.size)
                tar.addfile(info, reader)
            changed += reader.shrank
        else:
            tar.addfile(info)
            content_bytes += CONTENT_BLOCK_BYTES
        file_count += 1
        if info.isreg():
            content_bytes += _whole_blocks(info.size)
        directories.update(_parent_directories(rel_path))
    return {
        "file_count": file_count,
        "skipped": skipped,
        "changed": changed,
        "left_out": left_out,
        "content_bytes": content_bytes + len(directories) * CONTENT_BLOCK_BYTES,
    }


def _volume_owner(source: Path) -> dict:
    source_stat = source.stat()
    return {
        # Who owns the volume, so a restore onto a new one can give the files back to the Agent.
        "owner_uid": source_stat.st_uid,
        "owner_gid": source_stat.st_gid,
        # And its permissions: a new volume's root is open to everyone, and not every runtime
        # narrows it again at start.
        "owner_mode": stat.S_IMODE(source_stat.st_mode),
    }


def capture(source: Path, dest: Path, runtime: str) -> dict:
    archive_path = dest / ARCHIVE_NAME
    try:
        with tarfile.open(archive_path, "w:gz") as tar:
            counts = _add_tree(tar, source, runtime)
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            archive_path.unlink(missing_ok=True)
            raise DestinationFullError(
                f"The restore point volume ran out of space. Raise {SIZE_SETTING_NAME} and capture again."
            ) from exc
        raise

    manifest = {"bytes": archive_path.stat().st_size, **counts, **_volume_owner(source)}
    (dest / MANIFEST_NAME).write_text(json.dumps(manifest))
    return manifest


def _is_quota_refusal(exc: ClientError) -> bool:
    """Garage refuses an upload over the bucket quota when it completes, as AccessDenied."""
    error = exc.response.get("Error", {})
    return error.get("Code") == "AccessDenied" and "quota" in str(error.get("Message", "")).lower()


def _owner_metadata(owner: dict) -> dict[str, str]:
    return {
        OBJECT_OWNER_UID: str(owner["owner_uid"]),
        OBJECT_OWNER_GID: str(owner["owner_gid"]),
        OBJECT_OWNER_MODE: str(owner["owner_mode"]),
    }


def capture_to_object(
    source: Path,
    runtime: str,
    client: Any,
    bucket: str,
    key: str,
    max_bytes: int,
    *,
    over_budget_message: str = STORAGE_LIMIT_MESSAGE,
) -> dict:
    """Stream a zstd archive of `source` into one object, never holding it on disk.

    The upload stops as soon as it passes `max_bytes`: Garage checks the bucket quota
    only once every byte is already stored, so the quota cannot stop a large capture.
    `over_budget_message` says what set `max_bytes`; the quota is always the Agent's limit.
    """
    owner = _volume_owner(source)
    try:
        with (
            MultipartWriter(client, bucket, key, max_bytes=max_bytes, metadata=_owner_metadata(owner)) as writer,
            tarfile.open(fileobj=cast(Any, writer), mode="w|zst") as tar,
        ):
            counts = _add_tree(tar, source, runtime)
    except ByteBudgetExceeded as exc:
        raise StorageLimitError(over_budget_message) from exc
    except ClientError as exc:
        if _is_quota_refusal(exc):
            raise StorageLimitError(STORAGE_LIMIT_MESSAGE) from exc
        raise
    uploaded = writer.result
    if uploaded is None:
        raise RuntimeError("The archive upload did not complete")
    return {
        "bytes": uploaded.size,
        **counts,
        **owner,
        "object_key": key,
        "format": FORMAT_TAR_ZST,
        "sha256": uploaded.sha256,
    }


def _assert_member_is_safe(member: tarfile.TarInfo, target: Path) -> None:
    if posixpath.isabs(member.name) or ntpath.isabs(member.name):
        raise ArchiveValidationError(f"{member.name!r} is an absolute path")
    try:
        tarfile.data_filter(member, str(target))
    except tarfile.FilterError as exc:
        raise ArchiveValidationError(f"{member.name!r} is not safe to extract: {exc}") from exc


def validate_archive(archive_path: Path, target: Path) -> None:
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            _check_members(tar, target)
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ArchiveValidationError(f"The archive could not be read: {exc}") from exc


def _check_members(tar: tarfile.TarFile, target: Path) -> None:
    """Refuse any member extraction would reject, and read every file to its end."""
    for member in tar:
        _assert_member_is_safe(member, target)
        if not member.isfile():
            continue
        stream = tar.extractfile(member)
        if stream is None:
            continue
        while stream.read(_READ_CHUNK_BYTES):
            pass


def _members_content_bytes(tar: tarfile.TarFile) -> int:
    content_bytes = 0
    directories: set[str] = set()
    for member in tar:
        content_bytes += _whole_blocks(member.size) if member.isreg() else CONTENT_BLOCK_BYTES
        directories.update(_parent_directories(member.name))
    return content_bytes + len(directories) * CONTENT_BLOCK_BYTES


def archive_content_bytes(archive_path: Path) -> int:
    """What extracting the archive writes, counted as its capture counted `content_bytes`.

    Measured from the archive itself, so a restore point captured before captures recorded it,
    or whose measurements the API could not read, is checked too.
    """
    with tarfile.open(archive_path, "r:gz") as tar:
        return _members_content_bytes(tar)


def transfer_to_object(archive_dir: Path, client: Any, bucket: str, key: str, max_bytes: int) -> dict:
    """Copy a volume's gzip archive into one object byte for byte, then read the object back.

    The copy counts only once Garage returns the same bytes the volume holds, so a move
    never trades a good archive for a damaged one. The owner and permissions its capture
    recorded go into the object's metadata, as a capture into Garage puts them.
    """
    archive_path = archive_dir / ARCHIVE_NAME
    if not archive_path.is_file():
        raise ArchiveValidationError("The archive is no longer on its volume.")
    owner, mode = _recorded_volume(archive_dir)
    metadata = {OBJECT_OWNER_UID: str(owner[0]), OBJECT_OWNER_GID: str(owner[1])} if owner is not None else {}
    if mode is not None:
        metadata[OBJECT_OWNER_MODE] = str(mode)
    try:
        with (
            MultipartWriter(client, bucket, key, max_bytes=max_bytes, metadata=metadata) as writer,
            archive_path.open("rb") as source,
        ):
            while chunk := source.read(_READ_CHUNK_BYTES):
                writer.write(chunk)
    except ByteBudgetExceeded as exc:
        raise StorageLimitError(STORAGE_LIMIT_MESSAGE) from exc
    except ClientError as exc:
        if _is_quota_refusal(exc):
            raise StorageLimitError(STORAGE_LIMIT_MESSAGE) from exc
        raise
    uploaded = writer.result
    if uploaded is None:
        raise RuntimeError("The archive upload did not complete")
    try:
        reader = _HashingReader(client.get_object(Bucket=bucket, Key=key)["Body"])
        reader.drain()
    except ClientError as exc:
        raise ArchiveValidationError(f"The copy in Garage could not be read back: {_object_error(exc)}") from exc
    if reader.digest.hexdigest() != uploaded.sha256:
        raise ArchiveValidationError("The copy in Garage does not match the archive on its volume.")
    return {"bytes": uploaded.size, "object_key": key, "format": FORMAT_TAR_GZ, "sha256": uploaded.sha256}


class _HashingReader:
    """Passes an object's bytes through while hashing them."""

    def __init__(self, stream) -> None:
        self.stream = stream
        self.digest = hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        data = self.stream.read(size)
        self.digest.update(data)
        return data

    def drain(self) -> None:
        while self.read(_READ_CHUNK_BYTES):
            pass


def _object_error(exc: ClientError) -> str:
    error = exc.response.get("Error", {})
    return str(error.get("Message") or error.get("Code") or exc)


def _read_mode(archive_format: str) -> Literal["r|gz", "r|zst"]:
    mode = _READ_MODES.get(archive_format)
    if mode is None:
        raise ArchiveValidationError(f"Unknown archive format {archive_format!r}")
    return mode


def object_content_bytes(client: Any, bucket: str, key: str, archive_format: str) -> int:
    """What extracting an archive in Garage writes, read from the object itself.

    For an archive whose capture did not record it, such as one a volume held before
    captures measured their files.
    """
    response = client.get_object(Bucket=bucket, Key=key)
    with tarfile.open(fileobj=response["Body"], mode=_read_mode(archive_format)) as tar:
        return _members_content_bytes(tar)


def validate_object(client: Any, bucket: str, key: str, archive_format: str, sha256: str, target: Path) -> str:
    """Read the whole archive once without touching `target`, and return its ETag.

    The extraction pass reads the object again, and only while it still has this ETag.
    """
    mode = _read_mode(archive_format)
    try:
        response = client.get_object(Bucket=bucket, Key=key)
        reader = _HashingReader(response["Body"])
        with tarfile.open(fileobj=cast(Any, reader), mode=mode) as tar:
            _check_members(tar, target)
        reader.drain()
    except ClientError as exc:
        raise ArchiveValidationError(f"The archive could not be read: {_object_error(exc)}") from exc
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ArchiveValidationError(f"The archive could not be read: {exc}") from exc
    if sha256 and reader.digest.hexdigest() != sha256:
        raise ArchiveValidationError("The archive does not match the checksum recorded when it was captured.")
    return response["ETag"]


def volume_capacity_bytes(target: Path) -> int:
    """How much the volume can hold, leaving out the blocks its filesystem keeps for root.

    The Job may not run as root, and an emptied volume frees all the rest. Where storage does
    not enforce sizes this is the node's disk, so nothing is refused there.
    """
    stats = os.statvfs(target)
    reserved = stats.f_bfree - stats.f_bavail
    return (stats.f_blocks - reserved) * stats.f_frsize


def assert_archive_fits(target: Path, archive_dir: Path) -> None:
    assert_content_fits(target, archive_content_bytes(archive_dir / ARCHIVE_NAME))


def assert_content_fits(target: Path, needed: int) -> None:
    capacity = volume_capacity_bytes(target)
    if needed > capacity:
        raise ArchiveTooLargeError(
            f"The restore point's files take {needed / _GIB:.2f} GiB, more than the "
            f"{capacity / _GIB:.2f} GiB the agent's storage holds."
        )


# What formatting a block volume as ext4 leaves on it: the file system's, not the Agent's.
FILESYSTEM_ENTRIES = frozenset({"lost+found"})


def _agent_entries(target: Path) -> list[Path]:
    return [entry for entry in target.iterdir() if entry.name not in FILESYSTEM_ENTRIES]


def _is_new_volume(target: Path) -> bool:
    """Whether the volume holds none of an Agent's files yet, as one a move creates."""
    return not _agent_entries(target)


def _wipe_contents(target: Path) -> None:
    for entry in _agent_entries(target):
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _apply_ownership(target: Path, uid: int, gid: int) -> None:
    if not hasattr(os, "lchown"):
        return
    os.lchown(target, uid, gid)
    for dir_path, dir_names, file_names in os.walk(target, followlinks=False):
        for name in list(dir_names) + list(file_names):
            os.lchown(Path(dir_path) / name, uid, gid)


def _recorded_volume(archive_dir: Path) -> tuple[tuple[int, int] | None, int | None]:
    """The owner and permissions of the volume the archive was captured from, each when its
    capture recorded them."""
    try:
        manifest = json.loads((archive_dir / MANIFEST_NAME).read_text())
    except OSError, ValueError:
        return None, None
    uid, gid, mode = manifest.get("owner_uid"), manifest.get("owner_gid"), manifest.get("owner_mode")
    owner = (uid, gid) if isinstance(uid, int) and isinstance(gid, int) else None
    return owner, mode if isinstance(mode, int) else None


def apply_archive(target: Path, archive_dir: Path, *, recorded_owner: bool = False) -> None:
    """Replace the volume's contents with the archive's.

    The extraction filter drops each file's owner, so they are all given one. A volume in use is
    owned by its Agent already and keeps its owner and permissions. A new one, as moving an Agent
    to another size creates, is owned by whoever created it, so the files and the volume take
    those of the volume they were captured from, as they do with `recorded_owner` whatever the
    volume holds. Not every runtime takes its files back at start.
    """
    archive_path = archive_dir / ARCHIVE_NAME
    validate_archive(archive_path, target)

    # Read before the wipe empties a volume in use.
    use_recorded = recorded_owner or _is_new_volume(target)
    target_stat = target.stat()
    owner, mode = _recorded_volume(archive_dir) if use_recorded else (None, None)
    uid, gid = owner or (target_stat.st_uid, target_stat.st_gid)
    _wipe_contents(target)

    with tarfile.open(archive_path, "r:gz") as tar:
        tar.extractall(target, filter="data")

    _apply_ownership(target, uid, gid)
    if mode is not None:
        os.chmod(target, mode)


def _recorded_object_owner(metadata: dict[str, str]) -> tuple[tuple[int, int] | None, int | None]:
    """The owner and permissions an archive in Garage recorded, each when its capture did."""

    def number(name: str) -> int | None:
        value = metadata.get(name)
        return int(value) if value is not None and value.isdigit() else None

    uid, gid, mode = number(OBJECT_OWNER_UID), number(OBJECT_OWNER_GID), number(OBJECT_OWNER_MODE)
    owner = (uid, gid) if uid is not None and gid is not None else None
    return owner, mode


def apply_object(
    client: Any,
    bucket: str,
    key: str,
    archive_format: str,
    sha256: str,
    target: Path,
    *,
    recorded_owner: bool = False,
) -> None:
    """Put an archive from Garage back onto `target`, without spooling it to disk.

    Nothing is wiped until a full read of the archive has passed every check, and Garage
    has opened the object again for the extraction, pinned to the ETag the check saw. Owners
    follow `apply_archive`, with the recorded ones read from the object's metadata.
    """
    etag = validate_object(client, bucket, key, archive_format, sha256, target)
    try:
        response = client.get_object(Bucket=bucket, Key=key, IfMatch=etag)
    except ClientError as exc:
        raise ArchiveValidationError(f"The archive changed while it was being checked: {_object_error(exc)}") from exc

    with closing(response["Body"]) as body:
        # Read before the wipe empties a volume in use.
        use_recorded = recorded_owner or _is_new_volume(target)
        target_stat = target.stat()
        owner, mode = _recorded_object_owner(response.get("Metadata") or {}) if use_recorded else (None, None)
        uid, gid = owner or (target_stat.st_uid, target_stat.st_gid)
        _wipe_contents(target)
        with tarfile.open(fileobj=body, mode=_READ_MODES[archive_format]) as tar:
            tar.extractall(target, filter="data")

    _apply_ownership(target, uid, gid)
    if mode is not None:
        os.chmod(target, mode)


def restore(target: Path, backup: Path, archive_dir: Path, runtime: str) -> None:
    capture(target, backup, runtime)
    apply_archive(target, archive_dir)


def emit_result(manifest: dict) -> None:
    """Return the manifest to the API, which cannot read the destination volume."""
    sys.stdout.write(json.dumps(manifest) + "\n")
    sys.stdout.flush()


def emit_failure(message: str) -> None:
    """Report a reason the API surfaces verbatim on the restore point row."""
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


def _required_env(name: str) -> Path:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is required")
    return Path(value)


def _required_text(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is required")
    return value


def wait_for_garage(endpoint: str) -> None:
    """Wait until Garage accepts a connection, for at most GARAGE_WAIT_SECONDS.

    A pod can start before the cluster's network lets it reach Garage, and the S3 client gives up
    within a second or two of being refused. Past the wait the Job goes on, so whatever needs
    Garage first fails with its own reason and exit code. Nothing is printed: the Job's last line
    is what a failure is explained with.
    """
    url = urlsplit(endpoint)
    address = (url.hostname or "", url.port or (443 if url.scheme == "https" else 80))
    deadline = time.monotonic() + GARAGE_WAIT_SECONDS
    while True:
        try:
            with socket.create_connection(address, timeout=_GARAGE_CONNECT_SECONDS):
                return
        except OSError:
            if time.monotonic() >= deadline:
                return
            time.sleep(_GARAGE_RETRY_SECONDS)


def _bucket() -> tuple[Any, str]:
    client = garage_s3_client(
        _required_text(ENV_S3_ENDPOINT),
        _required_text(ENV_S3_ACCESS_KEY_ID),
        _required_text(ENV_S3_SECRET_ACCESS_KEY),
        read_timeout=120,
    )
    return client, _required_text(ENV_S3_BUCKET)


def _capture_into(source: Path, runtime: str, dest_dir: str | None, dest_object: str | None) -> dict:
    if dest_object:
        client, bucket = _bucket()
        max_bytes = int(_required_text(ENV_MAX_ARCHIVE_BYTES))
        limited_by_garage = os.environ.get(ENV_ARCHIVE_LIMITED_BY) == LIMITED_BY_GARAGE
        return capture_to_object(
            source,
            runtime,
            client,
            bucket,
            dest_object,
            max_bytes,
            over_budget_message=GARAGE_SPACE_MESSAGE if limited_by_garage else STORAGE_LIMIT_MESSAGE,
        )
    if not dest_dir:
        raise SystemExit(f"{ENV_DEST} or {ENV_DEST_OBJECT} is required")
    return capture(source, Path(dest_dir), runtime)


def _assert_fits(target: Path) -> None:
    archive_object = os.environ.get(ENV_ARCHIVE_OBJECT)
    if not archive_object:
        assert_archive_fits(target, _required_env(ENV_ARCHIVE))
        return
    recorded = os.environ.get(ENV_ARCHIVE_CONTENT_BYTES, "")
    if recorded.isdigit():
        assert_content_fits(target, int(recorded))
        return
    client, bucket = _bucket()
    assert_content_fits(
        target, object_content_bytes(client, bucket, archive_object, _required_text(ENV_ARCHIVE_FORMAT))
    )


def _apply(target: Path, recorded_owner: bool) -> None:
    archive_object = os.environ.get(ENV_ARCHIVE_OBJECT)
    if archive_object:
        client, bucket = _bucket()
        apply_object(
            client,
            bucket,
            archive_object,
            _required_text(ENV_ARCHIVE_FORMAT),
            os.environ.get(ENV_ARCHIVE_SHA256, ""),
            target,
            recorded_owner=recorded_owner,
        )
        return
    apply_archive(target, _required_env(ENV_ARCHIVE), recorded_owner=recorded_owner)


def main() -> None:
    mode = os.environ.get(ENV_MODE, MODE_CAPTURE)
    runtime = os.environ.get(ENV_RUNTIME, RUNTIME_HERMES)

    # Set only on a Job that uses Garage, and before anything on the volume is touched.
    if endpoint := os.environ.get(ENV_S3_ENDPOINT):
        wait_for_garage(endpoint)

    if mode == MODE_CAPTURE:
        source = _required_env(ENV_SOURCE)
        try:
            manifest = _capture_into(source, runtime, os.environ.get(ENV_DEST), os.environ.get(ENV_DEST_OBJECT))
        except StorageLimitError as exc:
            emit_failure(str(exc))
            raise SystemExit(1) from exc
        emit_result(manifest)
        return

    if mode == MODE_TRANSFER:
        client, bucket = _bucket()
        try:
            manifest = transfer_to_object(
                _required_env(ENV_ARCHIVE),
                client,
                bucket,
                _required_text(ENV_DEST_OBJECT),
                int(_required_text(ENV_MAX_ARCHIVE_BYTES)),
            )
        except (ArchiveValidationError, StorageLimitError) as exc:
            emit_failure(str(exc))
            raise SystemExit(1) from exc
        emit_result(manifest)
        return

    if mode != MODE_RESTORE:
        raise SystemExit(f"Unknown {ENV_MODE}: {mode}")

    target = _required_env(ENV_TARGET)
    backup = os.environ.get(ENV_BACKUP)
    backup_object = os.environ.get(ENV_BACKUP_OBJECT)

    try:
        if os.environ.get(ENV_FIT_CHECK) != FIT_CHECK_SKIPPED:
            _assert_fits(target)
    except ArchiveTooLargeError as exc:
        emit_failure(str(exc))
        raise SystemExit(EXIT_RESTORE_TOO_LARGE) from exc
    except tarfile.TarError, OSError, EOFError, ClientError:
        # An archive that cannot be read is refused by validation, with its own reason.
        pass

    if backup or backup_object:
        try:
            emit_result(_capture_into(target, runtime, backup, backup_object))
        except Exception as exc:
            emit_failure(f"pre-restore capture failed: {exc}")
            raise SystemExit(EXIT_BACKUP_FAILED) from exc

    try:
        _apply(target, recorded_owner=os.environ.get(ENV_OWNER) == OWNER_RECORDED)
    except Exception as exc:
        emit_failure(f"restore failed: {exc}")
        raise SystemExit(EXIT_RESTORE_FAILED) from exc
