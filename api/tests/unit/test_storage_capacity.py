"""How much a new volume of a given size holds for an Agent's files (AF-500).

The figures are what `mkfs.ext4` (e2fsprogs 1.47, defaults) leaves writable by a process that is
not root on a new volume of each size: its blocks less the file system's own, the 5% kept for
root, and the clusters ext4 holds back. The estimate must never exceed them, or a move passes its
check and then has its restore refused, and should stay close, or it refuses moves that fit.
"""

import pytest
from hamcrest import assert_that, close_to, equal_to, less_than_or_equal_to

from api.domains.agent_storage_sizes.models import GIB
from api.domains.agents.storage_capacity import MOVE_FIT_RATIO, move_limit_bytes, usable_bytes

# Writable share of a new ext4 volume of each size, measured.
_MEASURED = {
    1: 0.8847,
    2: 0.8921,
    3: 0.9051,
    5: 0.9145,
    10: 0.9228,
    20: 0.9250,
    50: 0.9279,
    100: 0.9285,
}


@pytest.mark.parametrize("gibibytes", sorted(_MEASURED))
def test_the_estimate_never_promises_more_than_a_new_volume_holds(gibibytes):
    usable = usable_bytes(gibibytes * GIB)

    assert_that(usable, less_than_or_equal_to(int(_MEASURED[gibibytes] * gibibytes * GIB)))
    assert_that(usable / (gibibytes * GIB), close_to(_MEASURED[gibibytes], 0.01))


def test_a_move_leaves_a_tenth_of_what_the_new_volume_holds():
    assert_that(move_limit_bytes(5 * GIB), equal_to(int(usable_bytes(5 * GIB) * MOVE_FIT_RATIO)))


def test_files_just_under_90_percent_of_a_1gi_volume_do_not_pass():
    # 0.9 of the nominal 1Gi is more than the volume can hold with room to spare.
    assert_that(int(0.895 * GIB) > move_limit_bytes(1 * GIB), equal_to(True))
