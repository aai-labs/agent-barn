# Restore points in Garage — change log

Status: Active
Epic: AF-517
Related context: [`../../adr/2026-12-02-restore-points-stored-in-garage.md`](../../adr/2026-12-02-restore-points-stored-in-garage.md), [`../agents.md`](../agents.md), [`../environment-health.md`](../environment-health.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../../guidelines/garage.md`](../../guidelines/garage.md), [`../../guidelines/operations.md`](../../guidelines/operations.md), [`../rbac/IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md), [`../agent-restore-points/CHANGELOG.md`](../agent-restore-points/CHANGELOG.md) (the AF-292 log)

## Current state

- Delivered: the decision ([ADR](../../adr/2026-12-02-restore-points-stored-in-garage.md)), the groundwork, new archives stored in Garage behind
  `RESTORE_POINT_STORAGE` (default `pvc`), Garage's free space and storage refusals on
  environment health, and the move of existing restore points into Garage behind
  `RESTORE_POINT_TRANSFER_ENABLED` (default off).
- In transition: a restore point lives on a volume or in Garage, and both are readable and
  restorable. `RESTORE_POINT_STORAGE`, `RESTORE_POINT_SIZE` and the four
  `RESTORE_POINT_TRANSFER_*` settings are temporary. A moved restore point keeps its volume for
  the grace period, so `make return-restore-points-to-volumes` can roll the move back.
- Next: AF-522, the rollout in each environment following
  [the operations guide](../../guidelines/operations.md#moving-an-environments-restore-points-into-garage):
  staging on `garage` for a week, a test with a large Agent, then transfers on until no restore
  point is left on a volume; then prod and the public deploy the same way; then the grace period
  everywhere. After that, AF-523 removes the volume path, the switch and the transfer, with a
  migration that refuses to run while any restore point is still on a volume.
- Staging has stored new restore points in Garage since 2026-12-29. Eight scheduled captures of
  seven Agents had run by that evening, and one Agent was restored from Garage with a safety
  backup taken first: a file made after the capture was gone, and no Job key was left. Captures
  and restores have since run there up to 5.2 GB.
- Blockers: the week of scheduled captures on staging is not over, a storage move through Garage
  has not yet finished there (repeat it once the fix below is deployed), no restore point has been
  moved there, and nothing is switched on in prod. Locally, against k3d and the Compose Garage, a
  capture onto a volume, a capture and a scheduled snapshot into Garage, a restore from Garage,
  a move and a restore from the moved copy, the rollback and a move after it, and the old
  volume's release all ran, with restored files matching byte for byte and no Job key, unfinished
  upload or orphan object left. No moved archive was over 40 MB; moving a large one is untested.

## Changes

### 2027-01-02 — AF-521 — A move can no longer lose an archive

- Fixed: when two passes overlapped (the job and a run by hand), the slower one could take a
  finished move for a failed one and delete its copy from Garage. Only the pass that settles a
  transfer now cleans up after it.
- Fixed: the old volume was deleted after the grace period without checking Garage. It now goes
  only once Garage holds the whole archive. A copy found missing or damaged sends the restore
  point back to its volume, in the release and in the regular archive check.
- Fixed: the rollback could point a restore point at a volume being deleted, and read only the
  operator's own setting. A release is now recorded before the volume goes, and the rollback
  checks the cluster for the setting and the volumes.
- Fixed: 50 restore points that could not move held up every other one. All are now considered
  on each run, and one whose volume is gone is reported as stopped.
- Fixed: a capture between its two tries could lose its Garage key to reconciliation.
- Changed: a grace period of 0 is refused, failed captures no longer count as still on volumes,
  and a move also needs the archive at the size its capture recorded.
- Verified with tests against the local Compose Garage. No transfer Job has run in a cluster.

### 2026-12-30 — A Job refused by Garage at its start

- Fixed: a capture's first failed pod no longer ends the capture. The API failed the restore
  point, revoked the Job's Garage key and let the Agent start again while the Job's second try
  was starting. It now waits for the Job's `Failed` condition.
- Fixed: a restore point Job waits up to a minute for Garage to accept a connection before it
  does anything. Restores get one try, so a refusal at the start failed them outright.
- Found on staging: new pods were refused by a healthy Garage within a second or two of
  starting, in 2 of the 4 capture Jobs looked at. One capture recovered on its second try; a
  storage move's backup did not, and the move ended with nothing changed. The likely cause is
  the NetworkPolicy reaching Garage's node after the pod starts, which was not proven.
- Tested on staging: a 5.2 GB Agent (21,208 files) was captured in 2 min 1 s to a 4.8 GB archive
  and restored in 4 min 29 s including its safety copy, every file identical. The Job's own
  memory peaked near 256 MB of its 768 MB limit. 15 GB and 40 GB Agents are untested.

### 2026-12-04 — AF-521 — Moving existing restore points into Garage

- Delivered: with `RESTORE_POINT_TRANSFER_ENABLED` on, reconciliation moves ready restore points,
  and failed restore targets that still hold an intact archive, from their volumes into Garage,
  up to `RESTORE_POINT_TRANSFER_MAX_CONCURRENT` at a time: manual and pre-update ones first, then
  the oldest. Each copy is read back and its SHA-256 checked before the row points at Garage.
  Agents with a capture or restore running, or in a storage move or managed update (whose backup
  may be restored at any moment), are skipped, and every move passes the capacity guard. A moved
  archive carries the owner and permissions its capture recorded in the object's metadata.
  While a restore point is moving, restore and delete answer 409 and retention leaves it alone.
- Delivered: a failed move is retried with a doubling wait and stops after
  `RESTORE_POINT_TRANSFER_MAX_ATTEMPTS`; stopped moves are counted in the reconciliation summary
  and turn Garage's environment health card to a warning. The old volume is deleted after
  `RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS`, and only while transfers are on.
- Changed: a migration adds `transfer_attempted_at` and `transferred_at`; the downgrade refuses
  while a restore point is moving or still holds its old volume. `make transfer-restore-points`
  runs one pass by hand and `make return-restore-points-to-volumes` is the rollback.
- Changed: the operations guide has the cutover runbook, the Garage sizing rule and the rollback.
  Docs: runtime and deployment, Agents, environment health.
- Follow-up: AF-522, the rollout.

### 2026-12-04 — AF-520 — Garage on environment health

- Delivered: environment health shows Garage's disk (its fullest node) under Storage, with the
  restore point archives it holds, where new restore points go and the reserve captures keep
  free. Its level follows the quota lines' thresholds; while restore points go to Garage, free
  space at or below the reserve is a warning too.
- Delivered: a failing, overdue or due scheduled backup says why storage would refuse the next one,
  decided at read time by the same check a capture runs. An Agent that is only due one is listed
  once storage would refuse it, not after two missed intervals.
- Delivered: Garage not answering is remembered for ten seconds, so a page load waits out its
  timeout once. Captures are refused for those ten seconds too.
- Decided: what the page may carry about Garage
  ([ADR](../../adr/2026-12-30-environment-health-shows-garage-and-held-up-backups.md), proposed).
- Changed: idle Agents count only their own volume claims and restore points are counted from the
  database, so a restore point's volume is no longer counted twice. Docs: environment health.
- Follow-up: AF-521, moving existing restore points into Garage.

### 2026-12-03 — AF-519 — New archives in Garage behind a switch

- Delivered: `RESTORE_POINT_STORAGE` (`pvc` by default, or `garage`) decides where new archives
  go; both kinds stay readable and restorable. With `garage`, capture streams a zstd tar into the
  Agent's bucket under a per-Job key held in a Job-owned Secret, and restore checks the archive's
  SHA-256 before wiping, then extracts the same object version.
- Delivered: capture, restore and scheduled snapshots are refused before any Job starts when
  Garage is not configured, the Agent is at its limit, or Garage would drop below its minimum free
  space. A failed restore target counts towards the limit, since it keeps its archive.
- Delivered: storage moves (AF-500) capture into and restore from Garage too. A restore from
  Garage judges whether the files fit before any safety copy, from the `content_bytes` the
  capture recorded (measuring the object only when there is none), and gives a new volume the
  captured owner and permissions, which travel in the object's metadata.
- Changed: reconciliation verifies stored archives, sweeps orphan objects and unfinished uploads,
  including what a failed capture left behind, and revokes stale Job keys. The jobs worker, which runs the restore point passes, already loads
  the Garage Secrets, in the cluster and in the local Compose stack. Docs: operations, runtime
  and deployment, Agents, Garage.
- Follow-up: AF-520, Garage on environment health.

### 2026-12-03 — AF-518 — Groundwork, no change in behaviour

- Delivered: nothing calls the new code yet; restore points still live on volumes.
- Changed: a migration records where and how each archive is stored (storage backend, object key,
  format, SHA-256, transfer state) and adds the `restore_point_bucket` journal. `pvc_name` is
  nullable; the downgrade refuses while Garage-backed rows or buckets exist.
- Changed: per-Agent restore point buckets with a quota and an abort-incomplete-uploads rule,
  reclaimed once the Agent is gone; short-lived per-Job keys limited to that bucket; a streaming
  multipart writer with a byte budget and SHA-256; the capacity guard reading Garage's free space.
  A capture is granted at most half of what is free unless the Agent needs more, and the whole
  grant is set aside while it runs (`archive_reserved_bytes`), so captures running together can't
  fill Garage. A changed `RESTORE_POINT_MAX_BYTES_PER_AGENT` reaches an existing bucket the next
  time it is used.
- Changed: `RESTORE_POINT_MAX_BYTES_PER_AGENT`, `RESTORE_POINT_GARAGE_MIN_FREE_BYTES`,
  `RESTORE_POINT_S3_JOB_ENDPOINT_URL` and `GARAGE_DATA_SIZE` through every config and deploy layer.
  Garage's NetworkPolicy admits restore point Jobs on S3 and the jobs worker, which runs the
  restore point passes, on S3 and admin. Local k3d pods reach the Compose Garage through an
  S3-only forwarder.
- Changed: docs: the Garage resize procedure (not yet run against a cluster), the operations
  settings and the RBAC brief.
- Follow-up: AF-519, storing new archives in Garage behind a switch.

### 2026-12-03 — AF-518 — Decision record

- Delivered: [`../../adr/2026-12-02-restore-points-stored-in-garage.md`](../../adr/2026-12-02-restore-points-stored-in-garage.md). Archives become objects in Garage: a bucket per Agent, a short-lived key per
  Job, streaming zstd archives checked by SHA-256, a capacity guard ahead of the bucket quota, and
  existing archives copied over before the volume code is removed.
- Changed: the tar Job ADR is superseded for storage; capture and restore stay tar Jobs.
  `docs/INDEX.md` routes to the new ADR and this log.
- Follow-up: the groundwork, with no change in behaviour.
