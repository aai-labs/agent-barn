# Measure volume usage from the kubelet, with each Agent's own figures as the fallback

Status: Proposed
Date: 2026-12-06
Origin: AF-506

Environment health showed each volume claim's requested size, which is what the quota charges, but not how full the volume is. A volume that fills stops what writes to it: an Agent stops working, and a full database volume stops the platform. This adds each volume's size, used and free space to the page as Platform Oversight Data under the [environment health ADR](2026-10-20-environment-health-as-platform-oversight-data.md), which says a new field is a classification decision. The platform is deployed by clients on clusters we do not run, so it has to work on any of them, including those where the platform owns only a namespace.

## Considered alternatives

- **Walk the files (`du` in each pod).** Slow on a large volume, needs exec into every pod, and counts what the files hold rather than what the storage has left. The figures come from the file system's own counters instead (`statvfs`), as `df` shows them.
- **Scrape the kubelet's `kubelet_volume_stats_*` into Prometheus.** Needs cluster-scoped `nodes/metrics`, and the monitoring chart's kubelet scrape is off on the shared cluster because the tenant cannot have it. On a cluster that allows it, reading the kubelet's summary directly gives the same figures without a new scrape.
- **Only the Agents' own figures.** Works on every cluster, but no in-pod health server runs beside the platform's own volumes (its databases, for one), and those are the ones whose filling stops everything.
- **Grant the kubelet read in the API chart.** The API authenticates with the kubeconfig in `POD_KUBECONFIG_B64`, not the chart's ServiceAccount, so the chart would have to be told which account to bind; and a chart that creates a ClusterRole cannot be installed by a deployer that owns only a namespace. The chart stays namespace-only.
- **Ask with a `SelfSubjectAccessReview` before reading.** It gives the answer a 403 already gives, for an extra call on every load, or a cache that delays picking up a new grant.

## Decision

- Each volume is measured from the kubelet's `stats/summary`, read through the API server's node proxy, for the nodes running the namespace's pods. That covers Agent and platform volumes alike.
- Where the kubelet cannot be read, an Agent's volume falls back to the figures its own health server exports (`agent_volume_size_bytes`, `agent_volume_used_bytes`, `agent_volume_available_bytes`, from `statvfs` on the data directory). Hermes and OpenClaw both export them. Platform volumes are then not measured.
- Whether the kubelet may be read is found out by reading it on every load: a 403 shows the source as `forbidden` and the fallback is used. A grant or its removal takes effect on the next load.
- The kubelet read is granted only on request, by `k8s/kubelet-stats-reader.yaml` (a ClusterRole for `get` on `nodes/proxy`) and a binding to the API's account, which `deploy.sh` makes when `KUBELET_STATS_SERVICE_ACCOUNT` is set.

## Consequences

- The read model adds, for each claim: its file system's size, used and available bytes, used over used plus available (as `df` computes it), a level, why it was not measured, and which source measured it (`kubelet` or `agent`). Numbers and fixed enums only; no path, node name or file name is carried.
- This is the platform's first cluster-scoped resource, against the rule that the platform needs none. It is an exception because nothing depends on it: it is never part of a chart, never applied unless asked for, and the page works without it. `get` on `nodes/proxy` cannot be limited to a namespace. It opens the kubelet's read API on every node, which covers every pod on the node in any namespace, logs included, so it is granted only where the cluster's owner accepts that. On the shared cluster it is not applied.
- An Agent can speak only for its own volume. Prometheus labels each series from the Service it scraped (`honor_labels` is off, so a label the pod sets is renamed), and a figure counts only for the claim mounted as `data` by that Agent's running pod. An Agent can report false figures for its own volume, which it can fill anyway; the kubelet's figure wins when there is one, and an Agent's volume never makes the page critical.
- A volume is not measured, rather than shown with a misleading figure, when no running pod mounts it, when nothing reported it, or when its file system is more than 1.25 times the claim's capacity, as on storage that does not enforce sizes (local-path, NFS without quotas), where the figure would be the host's disk.
- Levels are those of the capacity lines: a warning at 75% and critical at 90%. A platform volume at 90% makes the page critical; any volume at 75% or more makes it at least a warning.
- The health servers' figures reach a running Agent only once it is updated to the new healthz script; until then, without the kubelet, its volume shows as not measured.
