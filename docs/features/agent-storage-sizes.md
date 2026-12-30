# Agent Storage Sizes

## Read when

Read before changing the Agent Storage Size catalog, which storage sizes an Organization may choose, how an Agent's volume is sized, how an Agent moves to a smaller size, or what happens when a storage class does not enforce volume sizes.

## Role in the system

An **Agent Storage Size** is a named volume size from a catalog that Platform Administrators keep. It is separate from [Agent Sizes](agent-sizes.md) because what an Agent stores does not follow its CPU and memory: an Agent that clones repositories needs a large volume on a small container. Nobody types in custom values: a size is picked from the catalog. Delivered under AF-488; moving an Agent to a smaller size under AF-500.

## The catalog

- Stored in `agent_storage_sizes`: a unique `name`, `storage_bytes`, `enabled`, `is_default` and `sort_order`.
- The migration that created the table seeded **Standard** at 1Gi as the default, the volume every Agent had, so nothing changes until a Platform Administrator edits the catalog.
- `GET/POST /api/v1/platform/agent-storage-sizes` and `PATCH/DELETE /api/v1/platform/agent-storage-sizes/{id}`, behind `require_platform_admin`. A read-only API key of a Platform Administrator can list.

## Organization choice

- A Platform Administrator sets which sizes each Organization may choose beyond the default: `PUT /api/v1/platform/organizations/{id}/agent-storage-sizes`, stored in `organization_agent_storage_sizes`. The default is always choosable and never stored. Only enabled sizes can be added; one disabled since it was added may stay. `PlatformOrganizationRead.agent_storage_size_ids` lists the set.
- Any member reads what the Organization can choose, the default first: `GET /api/v1/organizations/{id}/agent-storage-sizes`.
- Owners and Admins choose, under `agent.size.manage`, the permission Agent Sizes use: on hire (`AgentCreate.agent_storage_size_id`) or later (`PUT /api/v1/organizations/{id}/agents/{agent_id}/agent-storage-size`). Choosing the default stores null, so the Agent keeps following the default wherever it moves. Bots share their parent's volume, so a Bot has no choice of its own. While an OpenClaw Agent has [Browser](agent-browser.md) on, a storage size under 2Gi is refused (`409`).
- Withdrawing or disabling a size leaves the Agents on it; it only stops it being chosen again. A size any Agent row is on, soft-deleted included, cannot be deleted (`409`).
- A choice is re-checked under share locks on the size and allowed-set rows, so a size withdrawn or disabled meanwhile is refused. Making an allowed size the default gives the old default to every Organization that can choose, so none loses a choice.
- `AgentRead` carries `agent_storage_size_id`, `agent_storage_size` (the size it gets now) and `provisioned_storage_bytes`, what its volume asks for as last read.

## Platform override

A Platform Administrator can give one Agent any enabled storage size, whether or not its Organization may choose it: `PUT /api/v1/platform/agents/{agent_id}/agent-storage-size`. Setting one locks it (`agent_storage_size_set_by_platform`), so the Organization's own change is refused (`409`) until the override is cleared with null, which puts the Agent back on the default. A size smaller than the Agent's volume moves its files, confirmed the same way as an Organization's choice (see below); the override is set once the move has succeeded. Clearing always succeeds and never moves anything: an Agent whose volume grew past the default keeps that volume. Clearing an Agent with no override changes nothing, so the size its Organization chose stays. Recorded as `agent.agent_storage_size.changed` with `by_platform`. The Platform Agents list carries each Agent's storage size, the lock and `provisioned_storage_bytes`.

## Moving to a smaller size

A Kubernetes volume claim can be enlarged but never shrunk, so a size smaller than `provisioned_storage_bytes` (the default the Agent would follow included, checked under the Agent's row lock) means a new volume. An Agent whose volume has not been read yet has no such limit; a Platform Administrator clearing an override only lifts the lock.

**Asking.** Without `move_data`, a smaller size is refused with `409` and the detail `{code: "STORAGE_MOVE_REQUIRED", message, provisioned_storage_bytes, content_bytes, content_measured_at, fit_limit_bytes}`: what the volume asks for, what the Agent's files took at the last capture that measured them and when (null if none did), and the most they may take for a move to that size to go ahead (see below). That is what the UI's confirmation shows, with how long ago the files were measured and a warning when they are over the limit. Sent again with `move_data: true`, the move is claimed and run as a background task, and the request answers `202`. The same holds for the Platform override. The size is only recorded once the files are on the new volume.

**The move** (`StorageMoveService`, `../../api/domains/agents/storage_move.py`) records each step on the Agent row before taking it:

1. `CAPTURING`: stop the Agent if it runs, wait until nothing holds its volume, and back it up as a `PRE_STORAGE_MOVE` restore point. The capture measures `content_bytes`, each archived file in whole 4 KiB blocks and each link and directory as one block. The files must take at most 90% of what the new volume holds, so the Agent has room to keep working. What it holds is estimated from the size (`storage_capacity.py`): a new ext4 file system loses its journal, inode tables, the 5% kept for root and the clusters ext4 holds back, which leaves about 88% of 1 GiB, 91% of 5 GiB and 93% of 100 GiB. The estimate follows `mkfs.ext4` with its defaults and stays just under what it measures at each size; storage formatted without the root reserve, as Ceph's RBD driver does, holds more, so there it only errs on the side of room. A backup that cannot start ends the move with nothing changed; one still running when the wait ends stops the move here, interrupted, with the Agent stopped, since its Job may still be reading the volume. Finishing the move waits for that same backup.
2. `REPLACING`: delete the volume claim and create it again, empty, at the new size under the same name `agent-{id}`, so nothing that mounts it changes. What the old volume asked for is recorded first, for recovery. The finished restore point Jobs that mount the volume are deleted first: their pods would hold its deletion until the Job TTL (an hour) reaps them. A Job still running is left, and the move stops interrupted once the volume has not gone within 300 seconds.
3. `RESTORING`: extract the backup onto the new volume, with no safety copy, since the backup is the copy. A restore onto an empty volume (one holding only `lost+found`, which formatting an ext4 block volume leaves, counts as empty, and that folder is kept) gives the files the owner the captured volume had, and its top directory the permissions it had: a new volume belongs to whoever created it and is open to everyone, and OpenClaw only takes back the volume's top directory at start, without narrowing it. A move's restore asks for that whatever the volume holds (`RESTORE_POINT_OWNER=recorded`), so one resumed after an earlier attempt died mid-extraction does not leave the files to root.
4. `STARTING`: record what the new volume asks for as `provisioned_storage_bytes`, not the size read again, since a Platform Administrator may have edited it or changed the default during the move; record the size (`agent.agent_storage_size.changed`, as the person who asked, even if it was made smaller since, which leaves the Agent with more than its size), start the Agent again if it was running and wait until it is ready, then remove the backup.

**How it ends** (`storage_move_outcome`, with `storage_move_failure_reason`):

- `SUCCEEDED`. If the Agent did not come up again, the files are on the new volume, the backup is kept and the reason says so.
- `NOT_STOPPED`: the Agent could not be stopped, as when another lifecycle operation holds it, so no backup was taken and nothing changed. An Agent still running is left as it is.
- `BACKUP_FAILED` or `TOO_LARGE`: the volume was never touched. The Agent runs again if it was running and was stopped, and any backup is removed.
- `MOVE_FAILED`: the new volume was refused or the restore failed. `RECOVERING` puts the volume back at its old size, restores the backup onto it and starts the Agent again if it was running. Resumed while the backup is still being restored, it waits for that restore, the recovery's own onto the volume already put back, and keeps it if it succeeded rather than replace the volume under it.

**Interrupted.** Only a definite failure changes course. Anything in doubt, such as a Job still running when the wait ends, a volume still being deleted, or a recovery that fails too, stops the move where it is with the backup kept, so nothing is undone on a guess and the Agent never starts on an empty volume. The task refreshes `storage_move_heartbeat_at` while it waits and clears it when it stops for any reason. A step with no heartbeat, or one older than `STORAGE_MOVE_STALE_SECONDS` (120), is interrupted. `POST /api/v1/organizations/{id}/agents/{agent_id}/storage-move/finish` (under `agent.size.manage`) and `POST /api/v1/platform/agents/{agent_id}/storage-move/finish` resume it from the step it reached (`202`); a running move, or none, is refused (`409`).

**Resumed after a deploy.** A move runs as a background task in one API process, so a deploy or a crash stops it wherever it was, with the Agent stopped. The `storage-move-resume` job (`storageMoveResume` in the API chart, every five minutes; `make resume-storage-moves` runs it by hand) finishes such moves without waiting for someone to press Finish. It takes a move only once its task let go of it or its heartbeat is older than `STORAGE_MOVE_ABANDONED_SECONDS` (900), far longer than a running move goes between beats, so it never runs one beside its own task. Each run takes one move, the longest-quiet first, from its step, as Finish does, recorded as `Agent Barn`; the others wait for the next runs, so a run is sized for one move's worst case. It counts its tries in `storage_move_auto_resumes` and gives up on a move after `STORAGE_MOVE_MAX_AUTOMATIC_RESUMES` (3), which then stays interrupted for someone to finish. Finishing by hand, or a new move, starts the count again. A run lasts at most 9000 seconds (two and a half hours), room for a backup, a failed restore, the recovery and the start at the chart's restore point timeouts (`captureTimeoutSeconds` 1800, `restoreTimeoutSeconds` 2700); one stopped at that limit leaves its move interrupted for the next run.

**While a move is unfinished**, running or interrupted, the Agent can't be started, stopped, restarted, deleted, updated or reconfigured, its storage size and Bots can't change, and its restore points can't be captured, restored or deleted. Each is refused with `409`, saying whether the move is running or was interrupted. A move is refused beside a managed update and the other way round. No scheduled snapshot is taken and retention removes nothing from the Agent, so its backup stays.

`AgentRead.storage_move` and `PlatformAgentRead.storage_move` carry `in_progress`, `interrupted`, `step`, `outcome`, `target_storage_size` (while a step is set), `restore_point_id` and `failure_reason`; null for an Agent never moved. The last outcome stays until the next move starts. There is no event of its own: the size change and the backup's `agent.restore_point.*` events record it.

A larger size never moves anything: it applies at the next start (see below), and storage that cannot grow keeps the volume it has.

**Restore points after a move.** An Agent keeps the restore points it had, and one taken on the larger volume can hold more than the smaller one does. Restoring a restore point whose `content_bytes` is more than `provisioned_storage_bytes` is refused (`409`, code `RESTORE_POINT_TOO_LARGE`, with both) before any Job runs; the restore point read says so in `fits_storage` (null when either is unknown), and the UI disables its Restore. A managed update's rollback is not checked, here or in its Job (`RESTORE_POINT_FIT_CHECK=skip`): it restores a backup of the same volume taken minutes earlier, and the Job's measure, which counts each link as a block and every file in whole blocks, could refuse a nearly full volume its own files. For every other restore the Job checks again from the archive itself, before its safety copy and the wipe, against what the volume can hold (`statvfs`, less the blocks kept for root), so a restore point captured before `content_bytes` existed is covered too. A refusal there exits `EXIT_RESTORE_TOO_LARGE`: the restore point goes back to ready with the reason and its unused backup is released, except during a storage move, whose restore fails so the move recovers rather than start the Agent on files never restored. A rollback whose restore still ends that way, from a Job built without the flag, fails the rollback for the same reason. The first check takes the size as it is, not the estimate a move uses: on storage formatted without the root reserve, or a volume grown since, the volume holds more than the estimate, and the Job, which reads the real volume, is the one to refuse. Where storage does not enforce sizes the volume is the node's disk, so only the first check applies.

## The volume

At every start, `AgentService._ensure_volume` resolves the Agent's storage size (its chosen one, else the default) and creates its volume claim asking for exactly that (`20Gi`). Kubernetes only reads a claim's request when it creates it, so for a claim that already exists:

- Smaller than the size: it is enlarged (`KubernetesClient.resize_pvc`). Storage that cannot grow (local-path) refuses, and so does a namespace storage quota with no room; either way the Agent starts on the volume it has, since its data is there, and a warning is logged.
- Larger than the size (the default moved down, or the catalog entry was edited down): it is left as it is. A start never shrinks a volume; only a confirmed move does.

`provisioned_storage_bytes` then records what the claim asks for, which is what decides whether a size needs a move. A claim whose size cannot be read leaves it as it was. Bots share their parent's volume.

A restore point's own volume holds the Agent's storage and a margin: the larger of its storage size and what its volume asks for, a tenth more and 512Mi, rounded up to 256Mi (a 1 GiB Agent gets 1792Mi, a 20 GiB one 23040Mi), and at least `RESTORE_POINT_SIZE`. The margin lets an archive of a full volume of incompressible data fit where sizes are enforced, since tar pads every file and the volume's own filesystem keeps space for itself (`RestorePointService._backup_volume_size`, `archive_volume_bytes`). Each one counts toward a namespace storage quota.

## How full it is

The `volume-alerts` job (`volumeAlerts` in the API chart, every ten minutes; `make run-volume-alerts` runs it by hand; locally the jobs worker runs it too) measures every live Agent's volume the way [environment health](environment-health.md) does (`EnvironmentHealthService.agent_volume_usage`) and records it on the Agent: `volume_used_bytes` and `volume_available_bytes` as `df` counts them, `volume_measured_at`, and, when it could not be measured, why in `volume_not_measured` (`not_mounted`, `size_not_enforced`, `no_reading`). A stopped Agent keeps the last figure it reported, with when. A pass whose measurement fails records nothing, rather than clearing every figure. It writes only those columns.

The Storage tile says how much is used ("300 MiB of 1 GiB used", "… when it last ran" for a stopped Agent), and the Agent page warns from 75% and again from 90%, with a link to the tile for whoever holds `agent.size.manage`. The UI applies the meters' thresholds (`METER_WARN_RATIO`, `METER_CRITICAL_RATIO`), the same as environment health's, and a warning never reads as 90% through rounding, as in the emails.

**Emails.** A running Agent whose volume reaches a level it has not been alerted at, warning (75%) or critical (90%), publishes `agent.volume.nearly_full`. `volume_alerted_level` records it in the same transaction that writes the figures and stages the Event, so a failure can delay an alert but never send it twice; one Agent that fails leaves the others recorded and fails the Job, and is tried again on the next pass. The write leaves `updated_at` alone, since it guards a person's edits against each other. A volume back below 70% clears it, so filling again alerts again; the gap below the warning level keeps a volume hovering around 75% from being emailed about on every pass that edges over it. Moving the Agent to a new storage size forgets the old volume's figures and level, and a pass that read the Agent before such a move finished writes nothing back. Bots share their Agent's volume and are never recorded on their own. A stopped Agent's last figure and a volume that can't be measured never alert, and leave the level as it was. `AgentVolumeEmailHandler` emails whoever holds `agent.size.manage` (Owners and Admins), with a link to the Agent's storage, unless the Agent was deleted since, which is read at send time. There is no switch to turn them off, as with the spend limit emails. Turning `volumeAlerts.enabled` off stops the job, so the emails and the figures stop for the whole deployment. Slack hears of the same volumes from the monitoring chart's `AgentVolumeNearlyFull` rule ([operations](../guidelines/operations.md)).

## Storage that doesn't enforce sizes

`STORAGE_ENFORCES_SIZE` (deploy setting, default `false`; Helm `storageEnforcesSize`; GitHub Variables per environment: `STORAGE_ENFORCES_SIZE` for production, `STAGING_STORAGE_ENFORCES_SIZE` for staging, `PUBLIC_STORAGE_ENFORCES_SIZE` for public hosted deploys) says whether the Agents' storage class (`AGENT_STORAGE_CLASS`, else `STORAGE_CLASS`; the API reads it as `STORAGE_CLASS`) holds a volume to the size it asks for. The API cannot read StorageClasses on a tenant cluster, so whoever deploys says so. While it is false, Platform Settings → Agent storage and the Organization card warn that sizes are not limits, and an Agent's Storage tile says it can store more. `GET /api/v1/platform/agent-storage-sizes/enforcement` and `OrganizationAgentStorageSizesRead.sizes_enforced` carry it.

On local-path the size is a label: the volume can fill the node's disk whatever it asks for, and it cannot be enlarged, so an Agent keeps the size its volume was created with.

## Invariants

- **Exactly one default, always enabled.** A partial unique index allows one default and a check constraint refuses a disabled one. The default can be neither disabled nor deleted (`409`), re-checked under the size's row lock so a delete can't race a default switch; making another size the default is how it changes, clearing the old default in the same transaction with every size row locked in id order. `is_default: false` is refused (`422`), and a size must be enabled before it becomes the default (`409`).
- **Whole gibibytes.** A size is a positive whole number of GiB, at most 1024Gi, so a volume claim requests exactly it (`5Gi`). The database checks both.
- **Names are unique, ignoring case and surrounding space** (`409`), held by a unique index on `lower(name)` when two saves race.

## Events

`platform.agent_storage_size.created`, `.changed` (one per field that moved; a default switch records both sides in one correlation) and `.deleted`, Platform scope, Security Audit. `agent.volume.nearly_full`, Organization scope, carries the Agent, the level and its figures, and is emailed. See [domain events](domain-events.md).

## Source map

| Concern | Authoritative source |
| --- | --- |
| Catalog model, validation | `../../api/domains/agent_storage_sizes/models.py` |
| Writes and their audit Events | `../../api/domains/agent_storage_sizes/repository.py` |
| Catalog rules | `../../api/domains/agent_storage_sizes/service.py` |
| Routes | `../../api/domains/agent_storage_sizes/routes.py` |
| Resolution for other domains | `../../api/domains/agent_storage_sizes/lookup.py` |
| An Agent's choice, whether it needs a move | `../../api/domains/agents/repository.py` (`set_agent_storage_size_with_event`) |
| Asking for, claiming and finishing a move | `../../api/domains/agents/service.py` (`set_agent_storage_size`, `request_storage_move`, `finish_storage_move`), `../../api/domains/agents/repository.py` (`claim_storage_move`, `resume_storage_move`, `find_abandoned_storage_moves`) |
| Finishing moves nobody is running | `../../api/domains/agents/storage_move_resume.py`, `../../api/jobs_app.py` (schedule and time limit) |
| How full each Agent's volume is, and its alerts | `../../api/domains/agents/volume_alerts.py`, `../../api/jobs_app.py` (schedule and time limit) |
| Storage emails | `../../api/domains/agents/event_handlers.py` (`AgentVolumeEmailHandler`), `../../api/infrastructure/email/templates/agent-volume-template.mjml` |
| Storage usage on the Agent page | `../../web/src/features/agents/components/agent-storage-tile.tsx`, `../../web/src/features/agents/components/agent-storage-full-notice.tsx` |
| Running a move | `../../api/domains/agents/storage_move.py` |
| The move's backup, measuring its files, ownership on a new volume | `../../api/domains/restore_points/service.py` (`capture_for_storage_move`, `restore_for_storage_move`, `discard_storage_move_backup`), `../../api/domains/agents/restore_point_job.py` |
| Creating and enlarging the volume | `../../api/domains/agents/service.py` (`_ensure_volume`), `../../api/domains/agents/builders/common.py` (`build_pvc`) |
| Migrations | `../../api/migrations/versions/7d3c1b0e5a92_add_agent_storage_sizes.py`, `../../api/migrations/versions/9b4e2f6a1c83_let_organizations_choose_agent_storage_sizes.py`, `../../api/migrations/versions/4f1a8c2d6e07_record_restore_point_content_bytes.py`, `../../api/migrations/versions/8c5d3e1f9a24_add_agent_storage_move_state.py` |
