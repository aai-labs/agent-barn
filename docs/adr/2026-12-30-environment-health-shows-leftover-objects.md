# Environment health shows deleted Agents' leftover objects, ConfigMaps and Secrets from the daily report

Status: Accepted
Date: 2026-12-30
Origin: the Dec 17 staging leftovers (a deleted Agent's Deployment, Service and 1Gi volume stayed behind), and the owner's plan for finding and removing them

The environment health page showed only orphaned volume claims, so a deleted Agent's leftover Deployment or Service, and the ConfigMaps and Secrets of Bots deleted before #642, were seen nowhere. The storage part now lists every deleted Agent's leftover objects with the [leftover report's](../features/agents.md#leftover-report) verdict, `leftover` or `no_proof`. Deployments, Services and volumes are judged on each load from the lists the page already reads. ConfigMaps and Secrets come from the daily report's last pass, kept in `agent_leftover_report`, because the page may not list them and reading two by name for every deleted Bot is too slow for a page load.

## Considered alternatives

- **Only the kinds the page lists.** No new table, but the Bots' ConfigMaps and Secrets, most of the backlog, would stay in the job's log line.
- **The whole list from the stored report.** One source, but volumes, shown live today, would be up to a day old.
- **Read ConfigMaps and Secrets by name on each load.** Current, but its cost grows with every deleted Bot, however old, and the page polls every minute.

## Consequences

- This adds a field to Platform Oversight Data, as [the environment health ADR](2026-10-20-environment-health-as-platform-oversight-data.md) requires a decision for. Each row carries an Agent id, the verdict and the kinds of object found (`deployment`, `service`, `volume`, `config_map`, `secret`). It never carries an object's name beyond the id, its labels, a Secret's or ConfigMap's contents, or the deleted Agent's name or Organization: an id with no live Agent is shown as that id alone, as orphaned claims are.
- ConfigMaps and Secrets on the page are only as fresh as the last pass, whose time the page shows (`reported_at`). One removed since still shows until the next pass, and one left since shows only after it.
- The page stays read-only. Removing leftovers is a separate change, with its own limits.
- The report's pass now writes one row per namespace to the database. It still only reads the cluster.
