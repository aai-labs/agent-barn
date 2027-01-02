# Environment health shows Garage's free space and the backups storage would refuse

Status: Proposed
Date: 2026-12-30
Origin: AF-520, in the epic AF-517

Restore points move into Garage ([ADR](2026-12-02-restore-points-stored-in-garage.md)), which also holds every Agent's artifacts, and a Garage low on space refuses every new one. A refused scheduled backup writes no row, so nothing showed that Garage was filling or that backups had stopped. A Platform Administrator needs to see both to act before Garage fills. This adds Garage's disk, what restore points take of it, and why storage would refuse an Agent's next backup, as Platform Oversight Data under the [environment health ADR](2026-10-20-environment-health-as-platform-oversight-data.md), which says a new field is a classification decision.

## Considered alternatives

- **Record each refused backup.** The page could then count skips. But a refused Agent stays first in line and is tried again every few minutes, so one full Agent would write hundreds of rows a day. Whether its next backup would be refused is worked out on each load instead, by the same capacity check a capture runs, so the two cannot disagree.

## Consequences

- The read model adds:
  - for Garage, the size, used and free bytes and used ratio of its fullest node's disk, and a level;
  - where new restore points go (`pvc` or `garage`) and the free space captures keep in reserve, both configuration;
  - how many restore point archives Garage holds and their bytes, summed across every Agent;
  - while restore points move off their volumes (AF-521), whether the move is on, and how many are still on a volume, moving, stopped after their last attempt, or moved but still holding their old volume;
  - for an Agent whose scheduled backups fail, are overdue or are due, why storage would refuse the next one: `not_configured`, `unavailable`, `agent_full` or `garage_full`; and how many Agents that holds up.
- `agent_full` tells a Platform Administrator that one Agent's restore points reached the limit every Agent shares. The Agent is named as failing and overdue backups already name it, and its own byte count is not carried here.
- It carries no bucket, key, object or node name, no Garage address, no error text from Garage and no `failure_reason` of a restore point.
- Garage's admin API is an optional source like the rest: when it cannot answer, the source shows as `unavailable`, the figures from the database still show, and the page is a warning.
