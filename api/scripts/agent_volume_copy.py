"""Copy one Agent volume into another and check the copy, inside a Job that mounts both.

`migrate_agent_storage` runs it with `python -m` in a Job on the API image. It uses the
standard library only and loads nothing else from the API. It reads SOURCE_DIR and DEST_DIR
(and MODE=measure to only count what the source holds), and prints one JSON line with the
files and bytes it saw.

The destination is cleared first, so a rerun after a partial copy starts clean. Ownership,
modes, timestamps and symlinks are kept. Unix sockets are skipped: a runtime recreates them,
and they can't be copied as files. The copy is then compared with the source, entry by
entry, and any difference fails the run.
"""

import hashlib
import json
import os
import shutil
import stat
import sys
from pathlib import Path

# A fresh ext4 filesystem has one; it belongs to the filesystem, not the Agent.
_FILESYSTEM_ENTRIES = {"lost+found"}


class CopyMismatch(Exception):
    pass


def _entries(root: Path):
    """Every path under root, parents first, skipping sockets and the filesystem's own entries."""
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        if here == root:
            dirnames[:] = sorted(name for name in dirnames if name not in _FILESYSTEM_ENTRIES)
        else:
            dirnames.sort()
        for name in dirnames + sorted(filenames):
            path = here / name
            if not stat.S_ISSOCK(path.lstat().st_mode):
                yield path


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _describe(path: Path) -> tuple:
    info = path.lstat()
    kind = stat.S_IFMT(info.st_mode)
    detail: object = None
    if stat.S_ISREG(info.st_mode):
        detail = (info.st_size, _digest(path), int(info.st_mtime))
    elif stat.S_ISLNK(info.st_mode):
        detail = os.readlink(path)
    return (kind, stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid, detail)


def manifest(root: Path) -> dict[str, tuple]:
    entries = {".": _describe(root)}
    for path in _entries(root):
        entries[str(path.relative_to(root))] = _describe(path)
    return entries


def measure(root: Path) -> dict[str, int]:
    files = total = 0
    for path in _entries(root):
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            files += 1
            total += info.st_size
    return {"files": files, "bytes": total}


def _clear(dest: Path) -> None:
    for child in dest.iterdir():
        if child.name in _FILESYSTEM_ENTRIES:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def _copy_attributes(source: Path, target: Path) -> None:
    info = source.lstat()
    os.chown(target, info.st_uid, info.st_gid, follow_symlinks=False)
    if not stat.S_ISLNK(info.st_mode):
        os.chmod(target, stat.S_IMODE(info.st_mode))
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))


def copy_volume(source: Path, dest: Path) -> dict[str, int]:
    _clear(dest)
    directories = [(source, dest)]
    for path in _entries(source):
        target = dest / path.relative_to(source)
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            target.mkdir()
            directories.append((path, target))
        elif stat.S_ISLNK(mode):
            target.symlink_to(os.readlink(path))
            _copy_attributes(path, target)
        elif stat.S_ISREG(mode):
            shutil.copyfile(path, target)
            _copy_attributes(path, target)
        else:
            # FIFOs and device nodes: recreate the node itself, never read through it.
            os.mknod(target, mode, path.lstat().st_rdev)
            _copy_attributes(path, target)
    # Directories last, deepest first: writing their children changed their timestamps.
    for path, target in reversed(directories):
        _copy_attributes(path, target)
    verify(source, dest)
    return measure(dest)


def verify(source: Path, dest: Path) -> None:
    expected, actual = manifest(source), manifest(dest)
    if expected == actual:
        return
    differing = sorted(name for name in expected.keys() | actual.keys() if expected.get(name) != actual.get(name))
    shown = ", ".join(differing[:10])
    more = f" and {len(differing) - 10} more" if len(differing) > 10 else ""
    raise CopyMismatch(f"the copy differs from the source at {shown}{more}")


def main() -> None:
    source = Path(os.environ["SOURCE_DIR"])
    if os.environ.get("MODE") == "measure":
        print(json.dumps(measure(source)))
        return
    try:
        summary = copy_volume(source, Path(os.environ["DEST_DIR"]))
    except CopyMismatch as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(1)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
