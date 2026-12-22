# Restore points in Garage — change log

Status: Active
Epic: AF-517
Related context: [`../../adr/2026-12-02-restore-points-stored-in-garage.md`](../../adr/2026-12-02-restore-points-stored-in-garage.md), [`../agents.md`](../agents.md), [`../environment-health.md`](../environment-health.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../../guidelines/garage.md`](../../guidelines/garage.md), [`../../guidelines/operations.md`](../../guidelines/operations.md), [`../rbac/IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md), [`../agent-restore-points/CHANGELOG.md`](../agent-restore-points/CHANGELOG.md) (the AF-292 log)

## Current state

- Delivered: the decision to store restore point archives in Garage ([ADR](../../adr/2026-12-02-restore-points-stored-in-garage.md)). No code has
  changed; every restore point still lives on its own volume.
- In transition: nothing yet.
- Next: AF-518 groundwork: the schema, per-Agent buckets, the Garage S3 helpers and the capacity
  guard, with no change in behaviour.
- Blockers: none.

## Changes

### 2026-12-03 — AF-518 — Decision record

- Delivered: [`../../adr/2026-12-02-restore-points-stored-in-garage.md`](../../adr/2026-12-02-restore-points-stored-in-garage.md). Archives become objects in Garage: a bucket per Agent, a short-lived key per
  Job, streaming zstd archives checked by SHA-256, a capacity guard ahead of the bucket quota, and
  existing archives copied over before the volume code is removed.
- Changed: the tar Job ADR is superseded for storage; capture and restore stay tar Jobs.
  `docs/INDEX.md` routes to the new ADR and this log.
- Follow-up: the groundwork, with no change in behaviour.
