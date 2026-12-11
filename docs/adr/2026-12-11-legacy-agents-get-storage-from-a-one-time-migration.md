# Legacy Agents get storage from a one-time migration, not a discovery scan

Status: Accepted
Date: 2026-12-11
Origin: follow-up to emailed attachments (PR #499), which an Agent without storage refuses

Agents created before Agent creation requested storage have no `artifact_bucket` row, so they
hold no files and refuse emailed attachments until someone with `agent.update` presses
**Provision** on each one. Migration `e7a3c9b1d5f2` writes, once, the PENDING request that
creation would have written for every live Agent that has no row. The rule that storage
requests come only from Agent creation or the authorized Provision action otherwise stands:
this is a deploy-run, one-time exception to it, chosen because a migration reaches every
installation, including ones we do not operate, where a per-Agent click or an operator
command would not.

## Considered alternatives

- **A recurring Agent-discovery scan** in artifact maintenance. Rejected: it would be a standing
  path that requests storage with no authorized action behind it, and it would re-request
  storage for any Agent that ever ends up without a row.
- **An operator-run backfill command.** Works on installations we operate, and nowhere else
  unless every operator learns to run it.
- **Leave it to Provision.** Keeps the rule intact and leaves every legacy Agent refusing files
  until someone notices.

## Consequences

- The migration only writes rows. The existing artifact maintenance pass provisions them, at
  most 100 per pass, so a large installation fills in over several passes.
- An Agent with any `artifact_bucket` row is skipped whatever its state, so `DELETING` and
  `DELETED` buckets are not revived, and deleted Agents get nothing.
- Agent creation writes no request while `ARTIFACT_S3_ENDPOINT_URL` is unset. The migration
  cannot follow that: the chart's migration Job is not given the setting. It writes the request
  regardless; without storage configured the row is inert, status stays `NOT_CONFIGURED`, and
  the Agent is provisioned if storage is configured later.
- Without `AGENT_TOKEN_ENCRYPTION_KEY` the migration logs a warning and writes nothing, rather
  than fail an installation's deploy: storage cannot work there, and Provision remains.
- Downgrade removes only requests this migration wrote that nothing has acted on, recognized
  by the single instant it gives `created_at`, `updated_at` and `retry_at`. A request that
  maintenance has attempted or completed is kept, because its bucket or key may exist in the
  object store. Keeping every row was the first choice, but untouched rows would then stop any
  downgrade past the bucket journal (`a4152d0e1f32` refuses while a live row exists) on every
  database with live Agents, including ones with no storage to purge.
- Agents created from now on while storage is unconfigured still have no row and still use
  Provision. No scan picks them up.
