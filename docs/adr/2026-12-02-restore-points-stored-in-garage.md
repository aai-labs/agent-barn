# Agent Restore Point archives are stored in Garage, not on per-restore-point PVCs

Status: Accepted
Date: 2026-12-02
Origin: AF-518 (epic AF-517)

Every Agent Restore Point archive is an object in the in-cluster Garage instead of a file on its
own PVC. A PVC per restore point reserves a whole volume per archive: on storage that enforces
volume sizes or has a minimum volume size, each one must be sized for the Agent's largest archive
or rounded up to the minimum, up to `scheduled max + max + 1` volumes per Agent. One Agent
already uses about 13 GB, so archives of tens of GB must work. Garage is already a required part of
every deployment and already holds per-Agent data behind per-Agent keys.

This supersedes the storage half of
[restore points use tar Jobs, not CSI snapshots](2026-09-10-restore-points-use-tar-jobs-not-csi-snapshots.md).
Its other half stands: capture and restore are still tar Jobs, and the archive still leaves out
credential material and regenerated state.

## Decision

- **One restore-point bucket per Agent** (`agent-restore-points-<agent UUID hex>`), separate from
  the Agent's artifact bucket. Garage grants keys per bucket, not per prefix, so a per-Agent bucket
  is what isolates one Agent's archives from another's. It also carries a per-Agent quota and is
  removed whole when the Agent is deleted. It is created at the Agent's first capture, so Agents
  that never take a restore point have none. The artifact bucket can't be shared: its deletion
  journal refuses non-empty buckets and its purge accepts only artifact keys.
- **A short-lived Garage key per Job.** The API creates a key with an expiry, allowed only on that
  Agent's restore-point bucket, hands it to the Job in a Secret the Job owns, and revokes it when
  the restore point resolves. A leaked key reaches one Agent's restore points for one Job's
  lifetime, and the Agent's own pod never sees it. The API keeps one long-lived key per bucket,
  stored encrypted like the artifact keys, for listing, checking and deleting archives.
- **The Job streams.** Capture writes the archive straight into a multipart upload, and restore
  reads it back in two streaming passes: one to validate, then one to extract after the wipe,
  both pinned to the same object version. Nothing is spooled to the node's disk, and the volume
  is still never wiped before the archive has been validated. The Job records a SHA-256 of the
  archive, and restore checks it before the wipe.
- **zstd for new archives.** Restore reads both the existing `tar.gz` archives and new `tar.zst`
  ones. On a mixed sample, zstd level 3 compressed about five times faster than gzip level 9 on
  one core and produced a smaller archive, which matters because a capture also bounds a managed
  update's backup step. It needs no new dependency.
- **Restore points require Garage.** With no Garage configured, a capture is refused, and a
  managed update's backup fails into the existing "update without backup" choice. There is no
  PVC fallback.
- **Restore points must not fill Garage.** Garage also stores artifacts, so a full disk would
  break artifact uploads on the whole platform. Garage checks a bucket quota only when a
  multipart upload completes, after every byte is on disk, so the quota can't stop a large
  upload. The protection is a free-space check before every capture and a byte budget the Job
  enforces while it uploads. The per-Agent bucket quota is a last backstop only.
- **Existing restore points are copied into Garage** unchanged, verified by hash, and their PVCs
  are deleted after a grace period. Waiting for them to age out doesn't work: retention never
  removes manual restore points, and a stopped Agent's scheduled snapshots don't rotate.
- **A temporary setting switches new captures between PVCs and Garage** while the move runs.
  Both readers stay in the API throughout, so a restore point is always read from where it was
  stored, and switching back is a setting change rather than an image rollback.

## Alternatives considered

- **One shared PVC per Agent holding all its archives.** It still needs one volume sized for the
  largest set of archives per Agent, and growing it depends on the storage class supporting
  expansion.
- **Presigned URLs instead of Job keys.** A multipart upload of unknown length would need a URL
  per part, thousands for one archive, issued before the size is known.
- **Uploading through the API.** It would put tens of GB per capture through the API pods.
- **One long-lived key per Agent for its Jobs.** Simpler, but a leaked key would keep working
  until someone rotated it.
- **gzip level 1.** About a third of zstd's speed on one core on the same sample, and larger.

## Consequences

- Garage becomes shared fate for artifacts and restore points. Its free space has to be watched,
  and it has to be sized for both. Resizing it is a system administrator's job, not something the
  code assumes.
- Garage keeps one copy on one node. Restore points are cheaper there, not safer: they are not an
  off-site backup.
- Garage backups include restore-point buckets, which will be most of their size. A backup copies
  Garage's whole store, which can't leave out single buckets.
- Archives are not encrypted at rest, as on the PVCs before. Garage only offers customer-provided
  keys (SSE-C).
- A Job key can delete or overwrite that Agent's other restore points, since Garage's write
  permission includes deletes. It can never reach another Agent's bucket.
- A live Job key sits in a namespace Secret, readable by anyone who can read Secrets there. The
  expiry and the revocation on resolve bound how long it is useful.
- The jobs worker, which runs the scheduled-snapshot and reconciliation passes, needs Garage
  administrative access to create buckets and keys and read free space. It already holds it for the
  artifact purge; besides the API, nothing else does.

## Revisit

- If Garage grows to several nodes or replicas, or gets an independent backup, revisit what the
  documentation says about restore points surviving a node loss.
- If backup size becomes a problem, a per-bucket backup over S3 could leave restore points out.
- If archives need encryption at rest, add SSE-C with a per-Agent key.
