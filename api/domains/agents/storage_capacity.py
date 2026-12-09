"""How much of an Agent's volume its files can use (AF-500).

A volume's storage size is what its claim asks for, but a new ext4 file system on it holds less:
its journal, inode tables and bitmaps, the 5% kept for root, and the clusters ext4 holds back all
come out first. The restore point Job refuses an archive larger than what the file system can
hold, so the API's checks, a move's and whether a restore point fits, use this estimate rather
than the nominal size.

It follows `mkfs.ext4` with its defaults, and stays just under what such a volume holds at every
size (see tests/unit/test_storage_capacity.py). Storage formatted without the root reserve, as
Ceph's RBD driver does, holds more, so there the estimate only errs on the side of room.
"""

from api.domains.agent_storage_sizes.models import GIB

_MIB = 1024**2

# A move goes ahead only while the files take at most this share of what the new volume holds,
# so the Agent has room to keep working once it runs again.
MOVE_FIT_RATIO = 0.9

# The 5% `mkfs.ext4` keeps for root, which the Job, not running as root, can't use.
_ROOT_RESERVE = 0.05
# Inode tables, bitmaps and the blocks kept to grow the file system: under 2% at every size.
_METADATA = 0.02
# ext4 holds back 2% of its clusters, at most 4096 4 KiB clusters, for its own use.
_HELD_BACK_SHARE = 0.02
_HELD_BACK_MAX = 16 * _MIB


def _journal_bytes(storage_bytes: int) -> int:
    """The journal `mkfs.ext4` gives a file system of this size (e2fsprogs' default table)."""
    for below, journal in (
        (1 * GIB, 16 * _MIB),
        (2 * GIB, 32 * _MIB),
        (16 * GIB, 64 * _MIB),
        (32 * GIB, 128 * _MIB),
        (64 * GIB, 256 * _MIB),
        (128 * GIB, 512 * _MIB),
    ):
        if storage_bytes < below:
            return journal
    return 1 * GIB


def usable_bytes(storage_bytes: int) -> int:
    """What a new volume of this storage size holds for an Agent's files."""
    held_back = min(int(storage_bytes * _HELD_BACK_SHARE), _HELD_BACK_MAX)
    overhead = _journal_bytes(storage_bytes) + int(storage_bytes * (_METADATA + _ROOT_RESERVE)) + held_back
    return max(0, storage_bytes - overhead)


def move_limit_bytes(storage_bytes: int) -> int:
    """The most an Agent's files may take for a move to this storage size to go ahead."""
    return int(usable_bytes(storage_bytes) * MOVE_FIT_RATIO)
