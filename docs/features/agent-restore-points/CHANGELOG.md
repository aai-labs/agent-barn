# Agent Restore Points — change log

Status: Active
Epic: AF-292
Related context: [`../agents.md`](../agents.md), [`../../architecture/runtime-and-deployment.md`](../../architecture/runtime-and-deployment.md), [`../rbac/IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md), [`../../adr/2026-09-10-restore-points-use-tar-jobs-not-csi-snapshots.md`](../../adr/2026-09-10-restore-points-use-tar-jobs-not-csi-snapshots.md)

## Current state

- Delivered: server-side capture, list, read, restore, and delete of an Agent Restore Point, with
  reconcile-on-read resolving rows from live Job status, lifecycle guards on start and delete,
  and `agent.restore_point.*` Domain Events.
- Delivered: reconciliation on a schedule (AF-297), so a row's status no longer depends on
  somebody reading it and restore point volumes no row owns are reclaimed.
- In transition: nothing. Tickets 1, 2 and 3 are complete.
- Delivered: scheduled snapshots of every running Agent (AF-401), kept on a rolling window.
- Delivered: moving an Agent to smaller storage (AF-500) goes through a `PRE_STORAGE_MOVE`
  restore point, and captures measure what their files take once restored.
- Next: moving the archives into Garage, tracked under AF-517 in
  [`../restore-points-in-garage/CHANGELOG.md`](../restore-points-in-garage/CHANGELOG.md). Storage remains unmetered per Organization — the bounds are
  `RESTORE_POINT_MAX_PER_AGENT` and `RESTORE_POINT_SCHEDULED_MAX_PER_AGENT`, both per Agent.
- Blockers: **no capture or restore has yet run end to end in a cluster with a rebuilt API
  image.** Every check so far is unit tests, mocked services, and the Kubernetes client against
  k3d. The `pods/log` grant is also unverified on staging and prod; without it a capture still
  runs but records no archive measurements and a generic failure reason. Watch the reconciler's
  first runs in staging before trusting the schedule — it is the one path here that deletes
  storage. The same goes for the scheduled snapshot CronJob, which now also deletes the oldest
  snapshots, and **no live capture has run against a real running Agent yet.**

## Changes

### 2026-12-06 — AF-500 — A move to smaller storage goes through a restore point

- Delivered: moving an Agent to a smaller storage size backs its files up as a restore point of
  the new origin `PRE_STORAGE_MOVE`, then restores them onto the new, smaller volume. The backup
  is visible in the Agent's restore points while the move needs it. It is removed once the Agent
  runs again on its new volume, or once a move that never touched the volume ends. It is kept
  when the move was interrupted, or when the Agent did not start again afterwards. The move
  itself is described in [`../agent-storage-sizes.md`](../agent-storage-sizes.md).
- Delivered: the capture Job measures `content_bytes`, what the files take once restored: each
  archived file in whole 4 KiB blocks, each link and directory one block. It is kept on the row
  (null for rows captured before it) and returned by the API. A move uses it to check the files
  fit, and the confirmation shows the latest one.
- Delivered: the capture records who owns the volume it reads. A restore onto an empty volume
  gives the files that owner, since the extraction filter drops each file's owner and a new
  volume belongs to whoever created it; OpenClaw only takes back its volume's top directory at
  start, so its files would otherwise stay root's. It also records the volume's permissions
  (`owner_mode`) and gives them to the empty volume's top directory, which is otherwise open to
  everyone: found on k3d, where a moved OpenClaw Agent's `~/.openclaw` went from 700 to 777. A
  restore onto a volume in use is unchanged. A volume holding only `lost+found`, which
  formatting an ext4 block volume leaves, counts as empty, and the restore keeps that folder.
- Changed: `PRE_STORAGE_MOVE` counts with the other automatic backups (`PRE_UPGRADE`,
  `PRE_RESTORE`) against `RESTORE_POINT_MAX_PER_AGENT`. The move's restore runs without a safety
  copy, since the backup is the copy; a failed one is made restorable again for recovery.
- Changed: while a move is unfinished, capture, restore and deletion are refused (`409`), no
  scheduled snapshot is taken, and retention removes nothing from the Agent.
- Delivered: `RestorePointService.release_agent_volume` deletes the finished restore point Jobs
  that mount an Agent's volume, so a move can delete it. Found on k3d: the backup's finished
  capture pod kept the old volume `Terminating` until the Job TTL, and the move stopped
  interrupted. Running Jobs are left alone.
- Delivered: a restore point larger than the Agent's storage now, as after a move to a smaller
  size, is refused (`409`, `RESTORE_POINT_TOO_LARGE`) before any Job runs, and its read carries
  `fits_storage`. The restore Job also measures the archive before its safety copy and exits
  `EXIT_RESTORE_TOO_LARGE` (4) when it would not fit the volume, so unmeasured restore points
  are covered; nothing changes, the row returns to `READY` with the reason, and the unused
  backup is released. A managed update's rollback is not checked.

### 2026-10-27 — AF-401 — Scheduled snapshots replace the reset

- Replaced: the "reset" built for AF-401 (back up, then empty the volume) was never merged. The
  requirement became scheduled snapshots a user can restore from.
- Delivered: a `<release>-restore-point-schedule` CronJob (`scheduling.py`, every 5 minutes) takes
  a `SCHEDULED` restore point of each running Agent whose newest one is older than
  `RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES` (default 360; 0 turns it off). At most
  `RESTORE_POINT_SCHEDULE_MAX_CONCURRENT` (default 2) run at once across the namespace, because
  each capture Job's memory limit counts against the namespace quota. Stopped Agents are skipped:
  their files do not change, and so are Agents with no running pod, since the capture is placed
  beside it. A skipped Agent does not take a slot from the next one in line. A failed attempt
  waits a full interval before the next one.
- Delivered: the snapshot is captured live, beside the running Agent, on the Agent pod's node.
  Capture now skips files that vanish mid-walk and pads files that shrink, counting them as
  `skipped` and `changed`. See [`../../adr/2026-10-27-scheduled-snapshots-capture-live.md`](../../adr/2026-10-27-scheduled-snapshots-capture-live.md).
  Both counts are kept on the row (`changed_file_count`, `skipped_file_count`, null for rows
  captured before them) and returned by the API. A row with either above zero says in the UI how
  many files changed while it was taken and that they may be incomplete or missing.
- Changed: `skipped` now means only files that vanished mid-capture. Entries the extraction filter
  refuses (the uv wheel links below, OpenClaw's plugin-store link to its global install) are left
  out of every capture, so they are counted apart as `left_out` in the manifest and never shown as
  changed. Counted together, every OpenClaw snapshot with a plugin installed warned that a file
  changed.
- Delivered: retention, applied by the reconciliation CronJob every 10 minutes, so it runs
  whether or not scheduled snapshots are on, and never inside a request. An Agent keeps its newest `RESTORE_POINT_SCHEDULED_MAX_PER_AGENT` (default 4) scheduled snapshots and only
  its newest failed one. Backups taken before an update or a restore now share
  `RESTORE_POINT_MAX_PER_AGENT` with the user's own captures: past it the oldest of those backups
  is deleted, but never the newest and never one a user took. Only ready rows count, and nothing
  is deleted while a managed update runs; the next pass after it removes the excess. Only Agents
  that would actually lose a row are picked, so an Agent over the limit by rows retention keeps
  is not revisited every run. A removal is `READY → DELETING`, then Job and volume, then the row;
  a row left `DELETING` is finished by reconciliation.
- Fixed: removing a restore point, by retention or by the user, now deletes every restore point
  Job that mounts its volume before the volume: its capture Job (which a ready row no longer
  names), restore Jobs that read it, and the restore Job that wrote it as a pre-restore backup
  (labelled with the restored snapshot, not the backup). Their finished pods kept the volume
  `Terminating` until the Job TTL (1h) reaped them.
- Fixed: the schedule and reconciliation CronJobs stop a run after 280s and 540s
  (`activeDeadlineSeconds`). Under `concurrencyPolicy: Forbid`, one run that never finished (a
  `Pending` pod, a hung call) skipped every later one, stopping snapshots or retention without an
  error. `make check-restore-points` (also on CI) renders the chart and checks both.
- Changed: the limit no longer refuses an update's own backup. A user's capture is still refused
  when their own captures reach the limit.
- Changed: a scheduled snapshot in progress blocks nothing (`has_blocking_operation` ignores it).
  A capture or a restore of the same Agent stops it first and removes it, so it neither reads as
  a schedule failure nor pushes the next snapshot a full interval out.
- Changed: the restore points section lists scheduled snapshots apart, with how often they are
  taken and how many are kept. The list response adds `scheduled_cap` and `schedule_interval_minutes`.
- Decision: reversed — `PRE_UPGRADE` backups are no longer kept forever; see retention above.
- Changed: `agent.restore_point.created` and `agent.restore_point.deleted` now reach the security
  audit trail, like `restored`. Scheduled snapshots and retention removals show the system actor
  "Agent Barn"; a user's own captures and deletes show the user.
- Changed: a restore point being removed (`DELETING`) blocks nothing. It never touches the
  Agent's volume, so start, stop, update, delete, capture and restore all go ahead beside it.
- Changed: a scheduled snapshot reads the Agent's volume and pod before it takes the lifecycle
  lock. It holds the lock only while it creates its volume and Job, so a user's start, stop or
  delete can still meet a 409 in that short window. Moving those two calls outside the lock
  would let a stop or delete land between the check and the Job.

### 2026-10-19 — AF-406 — Continue without a backup when the snapshot fails

- Fixed: a start withdraws the offer to update without a backup. The `BACKUP_FAILED` outcome was
  cleared only by the next update, so after a start, days of use and an unrelated stop, the page
  showed the old failure again and the server accepted an update with no backup over the newer
  data. A start now clears that outcome; the Agent keeps its pin.
- Delivered: `skip_backup` on the restore request and on `POST .../managed-update`. The UI offers
  it after the automatic backup fails ("Restore without backup snapshot" / "Update without backup
  snapshot"). The restore offer lives only in the browser. The update offer sits in the note that
  says the backup failed, and is shown at every screen width for as long as the Agent stays stopped
  with outcome `BACKUP_FAILED`, so it survives a reload. It was first placed in the update banner,
  which the navigation rework had made phone-only, so desktop never saw it.
- Delivered: the update accepts `skip_backup` only for a `STOPPED` Agent whose last outcome is
  `BACKUP_FAILED`. If the new image fails there is no rollback: the Agent is stopped and the
  outcome is the new `UPDATE_FAILED`.
- Delivered: a backup that fails before an update pins the Agent to the image its pod ran. The
  platform pin already names the new version, so before this a plain start ran it with no backup,
  and a failed update without a backup put back an empty pin and so started the new version again.
  Reverses "a capture that fails leaves the pin alone". The image comes from the pod or an existing
  pin only; when neither has it, no pin is set, since the platform's may already be the new one.
- Delivered: a restore that skipped its backup and then fails during extraction returns its target
  to `READY` with the reason on the row, so it can be tried again.
- Delivered: audit — `agent.managed_update.backup_skipped` and `backup_skipped` on
  `agent.restore_point.restored`.
- Not changed: a restore with `skip_backup` is not checked against a failed backup, because a
  restore already replaces the volume.

### 2026-10-07 — AF-201 — Managed update review fixes

- Fixed: a rollback restore Job killed with no output (OOM, deadline, eviction) was read as "never
  started" and returned the pre-update row to `READY`. The rollback then started the Agent on a
  wiped or half-extracted volume. `_restore_outcome` now reads the Job's own spec. A restore with no
  safety copy runs nothing before the wipe, so no missing manifest can prove the volume untouched,
  and it always fails.
- Fixed: after a failed rollback restore the pre-update row was `FAILED`, so the user had no way
  back through the product. The orchestrator now returns it to `READY`
  (`reopen_failed_restore`): a failed restore target keeps its volume, and the Job mounts that
  archive read-only.
- Fixed: nothing marked an update as running, so a stop, start, delete, second update, or deletion
  of the update's own backup could race it. A heartbeat column now does, and those are refused
  with `409`. `create_restore_point(origin=...)` and `restore_restore_point(capture_backup=...)`
  became one keyword, `managed_update=True`: the update's own capture and rollback restore are the
  only calls allowed through.
- Fixed: only `HTTPException` was caught, so a Kubernetes or database error escaped the task and
  could leave the Agent running unhealthy on the new image with no rollback. Every step boundary
  now catches everything.
- Changed: the update waits up to 120s for the stopped pod to release the volume before capturing,
  instead of having capture refuse after the 30s grace period with no one left to retry.
- Changed: the readiness window is 600s (was 120s), and image pull errors no longer end it early.
- Changed: how the update ended is recorded on the Agent (`last_managed_update`), not in
  `last_error`. Text stored there without a code is dropped at the read boundary, so the old
  rollback-failure message never reached anyone.
- Changed: `pinned_runtime_image` is set only by a rollback. A successful update clears it, and a
  failed capture leaves it alone. `update_available` is back to the plain digest comparison, which
  already catches a pinned Agent because the digest is computed from the image the pod starts on.
- Decision: automatic `PRE_UPGRADE` backups are kept until a user deletes them; nothing prunes them.

### 2026-10-05 — AF-201 — Managed updates wire restore points into the update flow

- Delivered: `POST /organizations/{org}/agents/{id}/managed-update`, returning `202` after
  scheduling the orchestration as a background task. It stops the Agent, captures a Restore
  Point labelled "Automatic backup before managed update" with the `PRE_UPGRADE` origin (the
  enum value reserved in the original migration and unused until now), starts the Agent on the
  current platform images, polls `get_pod_readiness` for `agent_update_ready_timeout_seconds`
  (new setting; default 600 since the review fixes above), and on failure rolls
  back by itself: deletes the leftover Deployment to free the RWO volume, restores the
  pre-update point with the recorded configuration replayed, and starts again.
- Decision: the orchestration reuses the public `create_restore_point` /
  `restore_restore_point` / `start_agent` seams rather than restating them — the only new
  primitives are `wait_until_terminal` (polls `reconcile_agent` so an unwatched capture
  resolves), the readiness poll, and the teardown. `create_restore_point` gained a
  keyword-only flag (now `managed_update`), so the HTTP route keeps emitting `MANUAL`.
- Decision: `RestorePointRepository.get_by_id` reads without an authorization scope, for the
  orchestrator that already holds the Agent.
- Decision: no new Domain Events. `agent.stopped` / `agent.started` and the
  `agent.restore_point.*` events already narrate the whole flow; a dedicated
  `agent.managed_update.*` event waits for a consumer.
- Limitation: the background task is process-local. A restart mid-update leaves the Agent where
  the update was; its heartbeat goes stale within two minutes, after which the user can carry it
  by hand, and the scheduled reconciliation resolves any non-terminal row. A durable queue is the
  price of resuming instead, not paid here.
- Limitation: a rollback that itself fails leaves the Agent in `ERROR`, with
  `last_managed_update` naming the restore point that holds the safe state. Automatic recovery
  is one deep, not two.
- Note: the update banner's button now calls the managed path; the explicit Restart control
  remains a plain stop-and-start with no backup, which is the deliberate safe-vs-destructive
  distinction between the two surfaces.

### 2026-09-23 — AF-292 — Restore no longer races the Agent it is replacing

- Fixed: capture and restore could run while the Agent's pod was still terminating. Stopping
  deletes the Deployment and returns, so the Agent reads as STOPPED for the length of its grace
  period — 30 seconds by default — while the pod keeps writing. ReadWriteOnce does not prevent
  this: it is enforced per node for attachable volumes, and the default `local-path` provisioner
  is a bind mount with nothing to attach, so a Job pod and a dying Agent pod can hold the same
  directory. A concurrent writer during the wipe reproduces `[Errno 39] Directory not empty`
  exactly, which is what a failed staging restore reported; the quieter outcome is a Pre-Restore
  backup captured mid-write.
- Changed: both flows now wait for the pod to be gone before creating any Job, and refuse with a
  409 saying to try again if it outlives the wait. The wait is taken outside the Agent's lifecycle
  lock, so start and stop stay responsive.
- Added: `has_pods_for_deployment` on the Kubernetes client. `get_pod_name_for_deployment` could
  not serve — it skips pods carrying a deletion timestamp, which is precisely the state that
  matters here.
- Note: the shared Kubernetes test double now answers `False` for that call by default. Every
  attribute of a `MagicMock` is otherwise truthy, which would read as a pod still terminating and
  refuse every restore point operation in the suite.

### 2026-09-23 — AF-292 — The plugin store travels with the archive

- Changed: OpenClaw's `npm` plugin store is captured instead of excluded, and the wipe is total
  again. Excluding it while wiping it destroyed the store with nothing to put back; sparing it from
  the wipe — the previous attempt — left current packages beside capture-time records in
  `state/openclaw.sqlite`, which is the same disagreement by another route. Capturing it makes the
  packages and their records roll back together.
- Reverted: the per-runtime preserved-path list. Restoring by sparing paths could not be made
  correct: the wipe is the only thing that prunes a revoked credential from the aai-cli store or a
  skill the Agent no longer has, so anything spared there is a leak, and anything not spared is the
  original bug.
- Changed: `start.sh` recreates the plugin store's link into the runtime image after a restore, and
  resolves the package directory before reading its version. The old version-check read a path that
  a half-finished install does not create, so it never passed `--force` and every later boot failed
  the same way — the state the staging Agent was stuck in.
- Changed: Hermes excludes `.cache`. Regenerable tool cache, and the largest thing on the volume.
- Note: a restore still does not repair a plugin store that is already broken. Recovery for an
  Agent in that state is `openclaw doctor --fix` or recreating it.

### 2026-09-23 — AF-292 — Capture cannot produce an archive restore would reject

- Fixed: a Hermes Agent whose volume held a uv wheel cache could not be restored at all. uv links
  its wheels to absolute paths under `/opt/data`; the restore mounts the volume at `/target`, so
  those links resolve outside the destination and the extraction filter refused the archive —
  failing the whole restore over one cache link. Reproduced against the real module on Linux.
- Changed: capture offers every member to the same `tarfile.data_filter` the extraction applies,
  and drops what it refuses, reporting the count as `skipped` beside the archive size. The
  destination passed is neutral rather than the live volume path: the filter is
  destination-sensitive, and filtering against `/opt/data` accepts exactly the link that `/target`
  rejects. A neutral destination is strictly the harshest, so it can over-drop but never
  under-drop.
- Changed: OpenClaw no longer drops every symlink at capture. That rule existed to keep the plugin
  store's link into the runtime image out of the archive; the filter now removes that link on its
  own evidence, and relative links that stay inside the volume — npm's `.bin` entries among them —
  survive a restore instead of being destroyed.
- Decision: hand-written rules about which links are safe kept drifting from what extraction
  actually accepts, and each divergence cost a whole restore. Deferring to the filter closes the
  class rather than the case, so a future pathological member cannot reintroduce it.

### 2026-09-23 — AF-292 — Restore no longer destroys unrecoverable runtime state

- Fixed: restoring an OpenClaw Agent bricked it. The wipe deleted everything on the volume while
  the exclusion sets kept the same paths out of the archive, so `openclaw.json` and `npm/` were
  destroyed with nothing to put back. `init-openclaw.js` merges into the existing config rather
  than writing a whole one, so a regenerated file lost `gateway.mode` and the gateway refused to
  start; the plugin store lost its install records and the host link into the runtime image, and
  the reinstall failed on every boot, leaving empty project directories behind. Observed on
  staging, and it would have happened to every OpenClaw restore.
- Changed: the wipe now spares a short per-runtime list — Hermes `config.yaml`, OpenClaw
  `openclaw.json` and `npm` — of state the runtime owns and cannot rebuild. Deliberately a strict
  subset of the archive exclusions, and much smaller: for the rest, the wipe is the only thing
  that prunes them, so sparing `.config/aai-cli` would leave a revoked credential on the volume
  and sparing `workspace/skills` would leave a removed skill. Tests pin both of those as still
  cleared.
- Changed: ownership is re-applied with `lchown` and skips the preserved paths. The npm store
  links to a path inside the *agent* image, which the restore Job's own image does not have, so
  following it would raise and abort a restore whose target had already been wiped.
- Note: a restore no longer repairs a corrupted runtime configuration or plugin store. That is
  the trade — those are what bricked the Agent — and the recovery is `openclaw doctor --fix`.

### 2026-09-21 — AF-298 — OpenClaw volumes with npm plugins could not be restored

- Fixed: capture drops symlinks whose targets are absolute or resolve outside the volume, while
  retaining relative links that resolve inside it. This prevents captured archives from
  containing links the extraction filter would reject.
- Updated by AF-292: OpenClaw's `npm/` store is now excluded from archives and preserved in place
  during restore. The symlink filter remains for captured paths outside that runtime-owned store.

### 2026-09-20 — AF-297 — Reclaim stranded restore points and orphaned volumes

- Changed: restore point PVCs and Jobs carry `agentbarn.io/restore-point-id`. Reclamation has to
  resolve a Kubernetes object back to the row that owns it, and `job_name` cannot serve: it is
  cleared when a row goes terminal, so every finished Job would look unowned. A restore Job is
  labelled with the restore point it restores *from*, matching the id its name already embeds,
  because one Job serves both that row and the Pre-Restore backup taken beside it.
- Changed (review): reclamation falls back to the resource's own name when the id label is
  absent. Label-only matching could never reach anything created before the label shipped — the
  exact leak this ticket targets — and re-warned about each one every ten minutes with nothing
  able to clear it. The names are generated by the same module that parses them
  (`restore-point-<uuid>`, `rp-cap-<uuid>`, `rp-res-<uuid>-<suffix>`), so the fallback is a second
  exact identifier, not a guess, and a resource matching neither route is still never deleted.
  The manual cleanup this previously required is no longer needed.
- Added: a `<release>-restore-point-reconciliation` CronJob on a 10-minute schedule, gated on
  `restorePoints.reconciliation.enabled` and modelled on the cost-sync template rather than the
  event reconciler's — this job talks to the Kubernetes API, so it needs the service account, the
  namespace and the mounted kubeconfig that the event reconciler does without. `agentbarn-api`
  chart `0.9.1` → `0.10.0`; `make reconcile-restore-points` runs one pass locally.
- Documented: the CronJob, its summary log line, the pre-`0.10.0` manual cleanup, and the three
  limits that keep the sweep conservative, in `operations.md`; the reconciliation pass and its
  label matching in `runtime-and-deployment.md`; and, in the RBAC brief, the narrow exception
  that lets scheduled background work query Agent-subordinate tables without an accessible-Agent
  join, with the three conditions it depends on.
- Added: `restore_points/constants.py`, and the claim the reconciler runs on. A restore point has
  no status to flip on claim, so the claim is `SELECT … FOR UPDATE SKIP LOCKED` over stale rows
  that bumps `updated_at` in the same transaction — which is what stops a concurrent run's
  staleness filter matching them. One claim covers both non-terminal rows and READY rows that
  still owe a configuration replay, because a second claim in the same run would find nothing the
  first had left.
- Added: `find_ready_rows_missing_volumes`, for the terminal rows the claim cannot reach — a READY
  row whose archive volume is gone is still offered for restore until something says otherwise.
  Its caller must establish that the volume listing succeeded, since an empty set matches
  everything.
- Moved: the 60-second pending grace from `service.py` to the new constants module, so the read
  path and the reconciler read one definition.
- Added: `reconcile_row(row, respect_grace=...)` and `apply_owed_replay(row)` on
  `RestorePointService`, the two seams the reconciler drives rather than restating what the read
  path already does. The read path keeps the grace window unchanged.
- Added: `restore_points/reconciliation.py` — a bounded pass that claims stale rows and resolves
  them from live Job status, applies any configuration replay they still owe, fails READY rows
  whose archive volume has gone, and deletes restore point Jobs and volumes no row owns. Bound by
  a batch size, a wall-clock budget, and a per-run deletion cap; wired through `@provider` and run
  as `python -c "… import main; main()"`, since `-m` re-imports the module under a second name and
  breaks the injector's Protocol bindings.
- Decision: the sweep destroys storage from a list-and-compare, so three things constrain it. An
  object younger than the minimum age is left alone, because it may belong to a row being
  provisioned right now. An object with no `restore-point-id` label is logged and never deleted,
  because it cannot be positively identified and guessing is worse than leaking. And an empty or
  failed volume listing fails no rows at all — an empty set matches every READY row, which is
  exactly the catastrophic case.
- Fixed (review): `resolved` counted a terminal row claimed only for the replay it owes. Such a
  row returns straight back out of resolution, so the summary reported work that did not happen;
  the reconciler now branches before calling rather than after.
- Changed (review): `startingDeadlineSeconds` on the CronJob. Left unset, the controller counts
  every missed window since the last run and stops scheduling permanently past 100 of them —
  about 17 hours of controller downtime at a 10-minute schedule, after which nothing is reclaimed
  until somebody notices. The other two CronJobs in the chart share this gap and are left for a
  separate change.
- Fixed: the reconciler deleted the archive of a healthy restore point. A READY row that still
  owed a configuration replay is claimed on purpose — that is how an owed replay is found, since
  it lives on a terminal row — but it was then put through the same resolution as a stranded
  operation. `job_name` is cleared when a restore completes, so that resolution saw a row with no
  Job, treated it as a capture that never produced one, and released its volume. The status write
  was correctly refused as terminal; the volume deletion ran anyway, so the row went on reporting
  READY with its archive gone until the missing-volume pass failed it. Resolution now skips
  terminal rows, and a capture releases its volume only when it is the caller that actually
  failed the row — either alone prevents it.
- Coverage: the defect survived because the reconciler's unit tests drive a fake service and the
  service's tests never run from a real claim, so nothing executed the claim and the real
  resolution together. There is now an integration test that runs `run_once` against the real
  service and repository.
- Added: `mark_ready_row_failed`, because `mark_failed` only transitions from non-terminal
  statuses and a READY row whose volume has gone is terminal — the existing method would have
  written nothing and the pass would have reported success while changing no row.
- Fixed: without `respect_grace`, the reconciliation pass would have resolved nothing. Claiming a
  row bumps its `updated_at`, which makes it look freshly committed to the 60-second grace that
  exists to protect a row whose Job has not been created yet — so every row the cron claimed
  would have been skipped as too young. The cron has already waited the longer staleness
  threshold to select the row at all.
### 2026-09-17 — OpenClaw archive safety

- Fixed: an OpenClaw Agent that had ever installed an npm plugin produced an archive that
  could never be restored. Every managed npm install links the core into the plugin project
  from `/usr/local`, outside the volume. The capture Job runs the API image, where that path
  does not exist, so the link is dangling; `os.walk` classifies entries by following them, a
  dangling link fails `is_dir` and arrives among the files, and `tarfile` records it with its
  absolute target. `data_filter` then rejects that member and the restore fails after the
  safety-net capture has already run. The Agent volume is untouched — validation precedes the
  wipe — but the restore point is unusable. Capture now drops a link whose target leaves the
  volume and keeps everything else, including links that stay inside it, such as npm's own
  `.bin` shims. Hermes was never affected: nothing on its volume is a symlink.
- Changed at the time: AF-298 captured `npm/` and `state/` together — OpenClaw records an install
  in `state/openclaw.sqlite`, and restoring that record beside a missing tree leaves an install
  that cannot be repaired. External links were omitted and the start script recreated them.
- Fixed (API): both restore point provisioning handlers log the exception. The reason stored
  on the row is deliberately reduced to fixed copy, so the cluster's own account of a
  rejection — which field it refused — had no surviving record anywhere.
- Fixed: `migrations/env.py` passes `disable_existing_loggers=False`. The model imports at the
  top of that file create every `api.*` logger before `fileConfig` runs, so a process that
  applies migrations in-process — the test harness runs them against a live app — silenced
  application logging for the rest of its life. No log assertion could pass, and existing
  tests asserting that secrets stay out of the logs were passing against empty output.

- Superseded: AF-298 replaced the earlier policy of excluding `npm/` and dropping all OpenClaw
  symlinks with capture of `npm/` and `state/`, omitting only links that resolve outside the
  volume. AF-292 later made `npm/` runtime-owned again: it is excluded from archives and left
  intact during restore. The symlink filter still applies to other captured paths and to both
  runtimes.

### 2026-09-14 — AF-298 — Restore points in the Agent configuration page

- Added: a "Restore points" section between "Agent-owned override" and "Danger zone" on the
  Agent configuration page. It lists each restore point with its label, capture time, size,
  status, and a badge for system-created (`PRE_RESTORE`) entries; captures, restores, and
  deletes from there; and shows a failed entry's reason.
- Added: the list polls while any entry is non-terminal or owes configuration replay, and stops
  once both are resolved. The API
  resolves a row's status only when someone reads it, so the poll is not a convenience — it is
  what advances a capture.
- Added: each entry shows its captured configuration as a diff against the Agent's current one.
  The comparison is made on pin identity — template scope, key and version; skill id and version
  — never on the rendered label, because an Organization fork shares its platform lineage's key
  and restarts at v1, and two distinct Skill lineages may share a name and version. The current
  side is read from the active configuration version, which is the only read carrying the pin's
  scope; the Agent DTO reports only "shared" or "override".
- Added: the restore dialog offers an opt-in, off-by-default replay of the recorded pins. Both
  permissions are settled when the restore is requested — `agent.update` for the configuration
  beside the lifecycle permission for the volume — because the configuration is written later,
  by reconciliation, once the Job confirms the volume is back. The recorded configuration is
  validated before the Job starts, so one that can no longer be applied refuses the restore
  rather than costing the Agent its files first; the intent is stored on the restore point, and
  the selection is rebuilt on the server from the stored manifest so that what was checked
  before the Job is what is written after it. A restore that fails leaves the configuration
  untouched, and nothing depends on a browser staying open. When the configuration cannot be
  applied by then, the volume restore stands and the row records why it did not follow, with a
  `POST …/restore-points/{id}/configuration` to try again.
- Fixed (API): the replay intent survives an interruption. It is stored on the row and swept
  separately from the status, so a process that stops between marking the restore done and
  writing the configuration leaves work the next read finds — the row is terminal by then, and
  the non-terminal sweep would never look at it again.
- Fixed (API): two readers cannot both apply the same replay. The intent is re-read under the
  Agent's lifecycle lock and cleared in the same transaction as the pins and audit events. An
  interrupted transaction leaves it pending. Pending replay blocks start, delete, and further
  volume operations; start and delete reconcile before taking the lock replay also needs.
- Fixed (API): a restore that did not replace the volume clears the intent instead of applying
  the configuration, including when provisioning the Job fails. A failed safety-net capture returns the 
  row to `READY` because its archive is still good, which is not the same as the restore having happened.
- Fixed (API): the deferred write is attributed to whoever asked for the restore. It used to
  name whoever captured the restore point — often a different person, and the system for an
  automatic backup.
- Fixed (UI): the list keeps polling while a replay is owed, because reconciliation only runs on
  a read; and when the last one clears, the Agent detail and configuration reads are refreshed,
  so the model, skills, template and diff stop showing what they showed before the replay.
- Changed (API): `select_agent_template`'s validation moved into a shared `SelectionValidator`,
  so the check that runs before a restore and the write that runs after it cannot drift. The
  Agent service keeps its helpers as delegations, so no existing call site moved.
- Fixed (API): credentials are checked only for the Skills a request adds or re-pins. A Skill
  lineage records its *newest* version's requirements, so checking every assigned required Skill
  meant a credential added to a version the Agent does not use blocked an unrelated template
  switch.
- Added: restore is confirmed by typing the Agent's name into a destructive `ConfirmationDialog`
  that names what is replaced and says plainly that the runtime's session history rolls back
  with the volume while the conversation record here does not.
- Added: the list pages. System-created backups and failed captures occupy the list without
  counting against the cap, so without paging they could bury every manual entry — and a row
  that cannot be reached holds a volume that cannot be reclaimed from the UI.
- Changed: once the API accepts the restore, the dialog stops offering the destructive submit.
  Re-submitting it would conflict with the running Job, or — after that Job finishes and the row
  returns to `READY` — start a second restore nobody asked for. What remains is an
  acknowledgement and, when the replay failed, a configuration-only retry.
- Fixed (API): required-skill validation demanded that *every* entry in a template's requirement
  map be assigned at its pinned version, which made an "at least one of" group unsatisfiable —
  the unchosen alternative failed the version check before the group check was reached, and its
  credentials were demanded too. Presence is now checked first and per the group contract, and
  versions and providers only for what the Agent actually holds. The helper predates this work
  and is shared with override publish and draft save; routing replay through it is what exposed
  the failure, and no test covered a group through the selection path.
- Fixed (API): group version checking is delegated to `_validate_required_skill_versions`, the
  validator `update_agent` already uses, so the two write paths accept the same configurations. A
  group needs one member at the required version; a second member assigned at a later version is
  the caller's business. Checking every assigned member instead meant a configuration
  `update_agent` had accepted could not be replayed.
- Fixed (API): the selection path validated provider coverage only for template-required Skills,
  so a replay could reintroduce an optional Skill whose credential had since been removed. Every
  prospective assignment is now checked.
- Fixed (API): a selection that moved only skill pins left the Agent row clean, so its
  `onupdate` timestamp never advanced and a stale `expected_agent_updated_at` stayed acceptable.
  The revision is now advanced explicitly, which also serializes concurrent selections — the
  timestamp check runs under the row lock, while the prospective-state validation does not.
- Fixed (API): the selection payload accepted an explicit null `approval_mode` or `verbose_mode`
  and forwarded it to non-nullable columns. Both are now rejected as validation errors, matching
  the validators `AgentUpdate` already carries. Null keeps its meaning for `model` alone.
- Fixed (UI): capture stays disabled until a page of restore points has actually arrived. Before
  that the hook reports cap 0 and an empty list, which reads exactly like an Agent with room to
  spare — so an Agent at its cap was offered an enabled button for the length of the request, and
  indefinitely if that request failed.
- Fixed (UI): the dialog cannot be dismissed while a replay is in flight. Pending state spans the
  whole operation rather than its mutations — between reading the Agent and submitting the
  selection nothing is pending, and a dialog closed in that window unmounts before its outcome
  exists, so a failure would be reported into nothing.
- Fixed (UI): the configuration replay builds its request from a read of the Agent taken at that
  moment. The detail query neither polls nor refetches on focus, so a dialog left open holds a
  snapshot, and both the concurrency timestamp and the set of skills to remove are statements
  about the Agent's present state — a retry built from the snapshot would be refused as stale
  every time without ever becoming correct.
- Fixed (UI): the list showed each entry's creation time even once the archive existed. It now
  shows the capture time, falling back to the request time labelled "(requested)" while a
  capture is queued or running.
- Changed (API): `select_agent_template` accepts the skill pins and runtime settings that must
  hold with the selected template, validates a template's required skill pins against the
  assignments the Agent will end up with rather than the ones it has, and commits the pin, the
  skills and the settings in one transaction. Without this a replay could not work: applying a
  template and its skills as two requests has each half judged against the other's unwritten
  state, so a recorded template whose required skill pin differs from the Agent's present one
  was refused even though every recorded version still existed. A rejected selection now writes
  nothing, which is what removes the half-applied replay rather than reporting it.
- Changed: capture and restore are disabled with the reason in a tooltip — Agent running, work
  already in flight, the cap reached with the count named, or the entry not ready — rather than
  surfacing a `409`.
- Changed (API): the config manifest recorded only the model, approval mode, and verbose flag,
  so the diff Ticket 1 promised had nothing to compare and the replay nothing to re-apply. It
  now also records the template pin and the Agent's skill pins, at manifest `version` 2. The
  pin is recorded as `template_selection_type` (`platform`, `organization`, `override`) rather
  than the display pin type, because the display type collapses platform and organization
  templates into "shared" and a replay has to tell them apart. A `version` 1 row still parses
  and reports its missing pins as "Not recorded", which is not the same as empty.
- Changed (API): the restore point list reports `cap` and `manual_count`. The cap counts
  neither system-created backups nor failed captures while `total` counts both, so a client
  could not work out its remaining headroom from the page.
- Changed (UI): `ConfirmationDialog` takes `confirmDisabled`, which is what lets a typed-name
  check gate confirmation without a second dialog component.
- Documented: `docs/features/agents.md` gains Restore points in the configuration-page surface
  and records the configuration manifest and its versioning, the section's permission gates, the
  selection path's explicit scope and prospective-assignment validation, and the replay's
  all-or-nothing semantics. The epic log does not stand in for that.

### 2026-09-14 — AF-292 — Ticket 1 review fixes

- Changed: OpenClaw's archive excluded every `workspace/*.md` except `USER.md`, so an Agent's own
  markdown was never captured and a restore destroyed it. It now excludes exactly the seven files
  its ConfigMap regenerates, as Hermes already did.
- Changed: a restore Job is no longer retried (`backoff_limit` 0; capture keeps 1). A retry
  re-ran the safety-net capture against the already-wiped volume, overwriting the good backup.
- Changed: reconcile no longer fails a row whose Job does not exist yet. Rows are committed
  before their Job is created and reads take no lock, so a read in that window could fail a
  healthy capture and — on restore — delete the archive being restored from. Missing Jobs are
  now acted on only after a 60s grace window, mirroring the event reconciler; the restore's
  `job_name` is written in the same update as `RESTORING`.
- Changed: a failed restore is classified by which phase failed, and releases nothing when that
  cannot be established. Previously a restore killed by its time limit deleted a complete backup.
- Observed: on local k3d, a Job killed by `activeDeadlineSeconds` has its pod deleted outright,
  taking the exit code and logs with it; the Job's `DeadlineExceeded` condition survives and now
  drives a failure reason naming the timeout setting instead of pointing at logs that no longer
  exist.
- Observed: the Kubernetes Python client's `read_namespaced_pod_log` returns the Python repr
  rather than the text when a log body is valid JSON, and a bytes repr for multi-line bodies.
  Every successful capture prints exactly one JSON line, so `archive_bytes` and `file_count`
  would have been `null` in production. `read_job_logs` now reads the raw response body. Mock
  tests could not catch this; the new k3d cases do.
- Coverage: the acceptance criterion tying each exclusion to the line that regenerates it was
  never implemented and is now a test, evidenced from the start scripts, `init-openclaw.js`,
  `aai_cli_artifacts.py`, and the OpenClaw ConfigMap builder itself.

### 2026-09-10 — AF-292 — Ticket 1

- Delivered: `POST/GET …/agents/{id}/restore-points`, `GET/DELETE …/restore-points/{id}`, and
  `POST …/restore-points/{id}/restore`. Capture and restore run as Kubernetes Jobs on the API's
  own image against a stopped Agent.
- Changed: new `agent_restore_point` table, two enums, and a partial unique index
  (`a7c3e91d5b48`); new `api/domains/restore_points/` domain; `batch/v1` support and Job-log
  reads on `KubernetesClient`; `batch/jobs` and `pods/log` added to `k8s/agent-farm-user*.yaml`;
  `API_IMAGE` and four `RESTORE_POINT_*` settings wired through the chart; `agentbarn-api`
  chart `0.8.0` → `0.9.0`; `202` added to the status-code list in `guidelines/code.md`.
- Decision: the archive excludes credential material, boot-regenerated state, and the durable
  message spool, and retains each runtime's agent-owned `USER.md`. Restore performs its
  safety-net capture and its extraction in a single Job, because a `202` endpoint cannot wait
  for the first to finish and chaining two Jobs would add a state machine whose failure mode is
  an extraction that never starts.
- Decision: no new Permission keys — reads on `activity.read`, mutations on
  `agent.lifecycle.manage`.
- Observed: five defects in the original design were corrected during implementation — the
  status set could not represent an in-flight restore (added `RESTORING`); the retention cap
  would have blocked the Pre-Restore capture a restore itself creates; the `CASCADE` foreign key
  never fires because Agents are soft-deleted; restore point PVCs and Jobs are unreachable from
  `delete_agent`'s name-based teardown and are now found by label; and hostile archives were
  rejected only during extraction, i.e. after the wipe, which is now done during validation.
- Follow-up: Tickets 2 and 3. The end-to-end `make test-api-k8s` round trip against real volumes
  is written but has not been run against a disposable cluster with a rebuilt API image.
