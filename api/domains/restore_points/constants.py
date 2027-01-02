RESTORE_POINT_RECONCILIATION_PENDING_GRACE_SECONDS = 60
RESTORE_POINT_RECONCILIATION_STALE_SECONDS = 900
RESTORE_POINT_RECONCILIATION_BATCH_SIZE = 100
RESTORE_POINT_RECONCILIATION_MAX_RUNTIME_SECONDS = 120
RESTORE_POINT_RECONCILIATION_MISSING_VOLUME_LIMIT = 50

RESTORE_POINT_POD_TERMINATION_TIMEOUT_SECONDS = 30
RESTORE_POINT_POD_TERMINATION_POLL_SECONDS = 1

RESTORE_POINT_ORPHAN_MIN_AGE_SECONDS = 1800
RESTORE_POINT_ORPHAN_DELETE_LIMIT = 20

# What a backup volume gets beyond the Agent's storage. A nearly full volume of incompressible
# data archives to more than its own size: tar adds a 512-byte header per entry and pads every
# file to 512 bytes, and gzip cannot shrink the data. The backup volume's own filesystem keeps
# space for inode tables (about 1.6% on ext4) and its journal (up to 128MiB below 128GiB).
RESTORE_POINT_ARCHIVE_MARGIN_PERCENT = 10
RESTORE_POINT_ARCHIVE_MARGIN_BYTES = 512 * 1024**2
# Backup volumes are rounded up to this, so their sizes stay readable.
RESTORE_POINT_ARCHIVE_ROUNDING_BYTES = 256 * 1024**2

# Why a moved restore point went back to the old volume it still held.
RESTORE_POINT_COPY_LOST_DETAIL = (
    "The copy in Garage was lost or damaged, so the restore point went back to its old volume."
)
