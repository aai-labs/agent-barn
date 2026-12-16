import errno
import json
import ntpath
import os
import posixpath
import re
import shutil
import stat
import sys
import tarfile
from pathlib import Path

ARCHIVE_NAME = "archive.tar.gz"
MANIFEST_NAME = "manifest.json"

MODE_CAPTURE = "capture"
MODE_RESTORE = "restore"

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

SIZE_SETTING_NAME = "RESTORE_POINT_SIZE"

EXIT_BACKUP_FAILED = 2
EXIT_RESTORE_FAILED = 3
# The archive's files would not fit the volume they were to be restored onto. Checked before
# anything else runs, so the volume and any safety copy are untouched.
EXIT_RESTORE_TOO_LARGE = 4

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


def capture(source: Path, dest: Path, runtime: str) -> dict:
    archive_path = dest / ARCHIVE_NAME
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
    try:
        with tarfile.open(archive_path, "w:gz") as tar:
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
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            archive_path.unlink(missing_ok=True)
            raise DestinationFullError(
                f"The restore point volume ran out of space while archiving. Raise {SIZE_SETTING_NAME}."
            ) from exc
        raise

    manifest = {
        "bytes": archive_path.stat().st_size,
        "file_count": file_count,
        "skipped": skipped,
        "changed": changed,
        "left_out": left_out,
        "content_bytes": content_bytes + len(directories) * CONTENT_BLOCK_BYTES,
        # Who owns the volume, so a restore onto a new one can give the files back to the Agent.
        "owner_uid": source.stat().st_uid,
        "owner_gid": source.stat().st_gid,
        # And its permissions: a new volume's root is open to everyone, and not every runtime
        # narrows it again at start.
        "owner_mode": stat.S_IMODE(source.stat().st_mode),
    }
    (dest / MANIFEST_NAME).write_text(json.dumps(manifest))
    return manifest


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
            for member in tar:
                _assert_member_is_safe(member, target)
                if not member.isfile():
                    continue
                stream = tar.extractfile(member)
                if stream is None:
                    continue
                while stream.read(_READ_CHUNK_BYTES):
                    pass
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ArchiveValidationError(f"The archive could not be read: {exc}") from exc


def archive_content_bytes(archive_path: Path) -> int:
    """What extracting the archive writes, counted as its capture counted `content_bytes`.

    Measured from the archive itself, so a restore point captured before captures recorded it,
    or whose measurements the API could not read, is checked too.
    """
    content_bytes = 0
    directories: set[str] = set()
    with tarfile.open(archive_path, "r:gz") as tar:
        for member in tar:
            content_bytes += _whole_blocks(member.size) if member.isreg() else CONTENT_BLOCK_BYTES
            directories.update(_parent_directories(member.name))
    return content_bytes + len(directories) * CONTENT_BLOCK_BYTES


def volume_capacity_bytes(target: Path) -> int:
    """How much the volume can hold, leaving out the blocks its filesystem keeps for root.

    The Job may not run as root, and an emptied volume frees all the rest. Where storage does
    not enforce sizes this is the node's disk, so nothing is refused there.
    """
    stats = os.statvfs(target)
    reserved = stats.f_bfree - stats.f_bavail
    return (stats.f_blocks - reserved) * stats.f_frsize


def assert_archive_fits(target: Path, archive_dir: Path) -> None:
    needed = archive_content_bytes(archive_dir / ARCHIVE_NAME)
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


def main() -> None:
    mode = os.environ.get(ENV_MODE, MODE_CAPTURE)
    runtime = os.environ.get(ENV_RUNTIME, RUNTIME_HERMES)

    if mode == MODE_CAPTURE:
        emit_result(capture(_required_env(ENV_SOURCE), _required_env(ENV_DEST), runtime))
        return

    if mode != MODE_RESTORE:
        raise SystemExit(f"Unknown {ENV_MODE}: {mode}")

    target = _required_env(ENV_TARGET)
    backup = os.environ.get(ENV_BACKUP)
    archive_dir = _required_env(ENV_ARCHIVE)

    try:
        if os.environ.get(ENV_FIT_CHECK) != FIT_CHECK_SKIPPED:
            assert_archive_fits(target, archive_dir)
    except ArchiveTooLargeError as exc:
        emit_failure(str(exc))
        raise SystemExit(EXIT_RESTORE_TOO_LARGE) from exc
    except tarfile.TarError, OSError, EOFError:
        # An archive that cannot be read is refused by validation, with its own reason.
        pass

    if backup:
        try:
            emit_result(capture(target, Path(backup), runtime))
        except Exception as exc:
            emit_failure(f"pre-restore capture failed: {exc}")
            raise SystemExit(EXIT_BACKUP_FAILED) from exc

    try:
        apply_archive(target, archive_dir, recorded_owner=os.environ.get(ENV_OWNER) == OWNER_RECORDED)
    except Exception as exc:
        emit_failure(f"restore failed: {exc}")
        raise SystemExit(EXIT_RESTORE_FAILED) from exc
