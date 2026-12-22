# Restore points in Garage — change log

Status: Active
Epic: AF-517
Related context: [`../../adr/2026-12-02-restore-points-stored-in-garage.md`](../../adr/2026-12-02-restore-points-stored-in-garage.md), [`../agents.md`](../agents.md), [`../environment-health.md`](../environment-health.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../../guidelines/garage.md`](../../guidelines/garage.md), [`../../guidelines/operations.md`](../../guidelines/operations.md), [`../rbac/IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md), [`../agent-restore-points/CHANGELOG.md`](../agent-restore-points/CHANGELOG.md) (the AF-292 log)

## Current state

- Delivered: the decision ([ADR](../../adr/2026-12-02-restore-points-stored-in-garage.md)) and the groundwork for it: the schema, per-Agent restore point
  buckets, per-Job keys, the Garage S3 helpers and the capacity guard. Nothing calls them yet;
  every restore point still lives on its own volume.
- In transition: `pvc_name` is nullable and the new storage columns are unused.
- Next: AF-519, storing new archives in Garage behind a switch.
- Blockers: none.

## Changes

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
