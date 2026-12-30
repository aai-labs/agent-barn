# The leftover report removes what deleted Agents provably left behind, volumes included

Status: Accepted
Date: 2026-12-30
Origin: the Dec 17 staging leftovers, and the owner's decision of Dec 29 that, after a report-only trial, the job also removes leftover volumes

A deleted Agent's objects can stay in the cluster, holding quota and disk, and nothing removed them. The `agent-leftover-report` job may now remove the Deployment, Service, volume, ConfigMap and Secret of an Agent it judges `leftover`, when `AGENT_LEFTOVER_CLEANUP_ENABLED` (the chart's `agentLeftoverReport.cleanupEnabled`) is on. It is off by default, so each environment turns it on only after its report has been read. A volume's data is gone for good. That is accepted because an Agent is never undeleted, and its restore points are separate objects that the cleanup never touches.

## Considered alternatives

- **Report only, and remove by hand.** Safe, but the backlog of deleted Bots' ConfigMaps and Secrets, and each new leftover, would wait on a person with cluster access, which is what the environment health work set out to remove.
- **Remove everything but volumes.** A volume is the costly part: the Dec 17 leftover held a 1Gi claim against the quota.
- **Remove in the delete itself, retried.** #642 closed the known ways a delete leaves objects behind. A pass over what is actually in the cluster also finds the ones made in ways not yet known.

## Consequences

- Only a `leftover` Agent's objects are removed: its row is deleted, or it has no row but an `agent.deleted` event. An Agent with no proof is never removed, nor a deleted Bot whose Parent Agent runs, nor anything younger than 30 minutes, or deleted less than 15 minutes ago.
- Each Agent is handled under its lifecycle lock. The row and the event are read again and judged once more, and an Agent another change holds is left for the next day. Each object is deleted only while it still has the uid the pass found, so one made again under the name since is refused.
- At most ten Agents a day. Any database or cluster error stops the pass, and the next day's takes it up.
- Each Agent's removal is audited as `platform.agent_leftovers.removed`, at Platform scope, with the kinds and no names. What a pass removed also leaves the environment health page at once.
- Restore point objects are never an Agent's leftovers: the report leaves out anything labelled `agentbarn.io/component=restore-point`.
