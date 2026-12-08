# Agent Storage Sizes

## Read when

Read before changing the Agent Storage Size catalog, which storage sizes an Organization may choose, how an Agent's volume is sized, or what happens when a storage class does not enforce volume sizes.

## Role in the system

An **Agent Storage Size** is a named volume size from a catalog that Platform Administrators keep. It is separate from [Agent Sizes](agent-sizes.md) because what an Agent stores does not follow its CPU and memory: an Agent that clones repositories needs a large volume on a small container. Nobody types in custom values: a size is picked from the catalog. Delivered under AF-488.

## The catalog

- Stored in `agent_storage_sizes`: a unique `name`, `storage_bytes`, `enabled`, `is_default` and `sort_order`.
- The migration that created the table seeded **Standard** at 1Gi as the default, the volume every Agent had, so nothing changes until a Platform Administrator edits the catalog.
- `GET/POST /api/v1/platform/agent-storage-sizes` and `PATCH/DELETE /api/v1/platform/agent-storage-sizes/{id}`, behind `require_platform_admin`. A read-only API key of a Platform Administrator can list.

## Organization choice

- A Platform Administrator sets which sizes each Organization may choose beyond the default: `PUT /api/v1/platform/organizations/{id}/agent-storage-sizes`, stored in `organization_agent_storage_sizes`. The default is always choosable and never stored. Only enabled sizes can be added; one disabled since it was added may stay. `PlatformOrganizationRead.agent_storage_size_ids` lists the set.
- Any member reads what the Organization can choose, the default first: `GET /api/v1/organizations/{id}/agent-storage-sizes`.
- Owners and Admins choose, under `agent.size.manage`, the permission Agent Sizes use: on hire (`AgentCreate.agent_storage_size_id`) or later (`PUT /api/v1/organizations/{id}/agents/{agent_id}/agent-storage-size`). Choosing the default stores null, so the Agent keeps following the default wherever it moves. Bots share their parent's volume, so a Bot has no choice of its own.
- Withdrawing or disabling a size leaves the Agents on it; it only stops it being chosen again. A size any Agent row is on, soft-deleted included, cannot be deleted (`409`).
- A choice is re-checked under share locks on the size and allowed-set rows, so a size withdrawn or disabled meanwhile is refused. Making an allowed size the default gives the old default to every Organization that can choose, so none loses a choice.
- `AgentRead` carries `agent_storage_size_id`, `agent_storage_size` (the size it gets now) and `provisioned_storage_bytes`, what its volume asks for as last read.

## Platform override

A Platform Administrator can give one Agent any enabled storage size, whether or not its Organization may choose it: `PUT /api/v1/platform/agents/{agent_id}/agent-storage-size`. Setting one locks it (`agent_storage_size_set_by_platform`), so the Organization's own change is refused (`409`) until the override is cleared with null, which puts the Agent back on the default. Clearing always succeeds: an Agent whose volume grew past the default keeps that volume. Clearing an Agent with no override changes nothing, so the size its Organization chose stays. Recorded as `agent.agent_storage_size.changed` with `by_platform`. The Platform Agents list carries each Agent's storage size, the lock and `provisioned_storage_bytes`.

## A volume only grows

A Kubernetes volume claim can be enlarged but never shrunk. A size smaller than `provisioned_storage_bytes`, the default the Agent would follow included, is refused (`409`), checked under the Agent's row lock. The one exception is a Platform Administrator clearing an override, which only lifts the lock; the volume stays as it is. An Agent whose volume has not been read yet has no such limit.

## The volume

At every start, `AgentService._ensure_volume` resolves the Agent's storage size (its chosen one, else the default) and creates its volume claim asking for exactly that (`20Gi`). Kubernetes only reads a claim's request when it creates it, so for a claim that already exists:

- Smaller than the size: it is enlarged (`KubernetesClient.resize_pvc`). Storage that cannot grow (local-path) refuses, and so does a namespace storage quota with no room; either way the Agent starts on the volume it has, since its data is there, and a warning is logged.
- Larger than the size (the default moved down, or the catalog entry was edited down): it is left as it is. Nothing ever shrinks.

`provisioned_storage_bytes` then records what the claim asks for, which is what the growth rule above reads. A claim whose size cannot be read leaves it as it was. Bots share their parent's volume.

A restore point's own volume holds the Agent's storage and a margin: the larger of its storage size and what its volume asks for, a tenth more and 512Mi, rounded up to 256Mi (a 1 GiB Agent gets 1792Mi, a 20 GiB one 23040Mi), and at least `RESTORE_POINT_SIZE`. The margin lets an archive of a full volume of incompressible data fit where sizes are enforced, since tar pads every file and the volume's own filesystem keeps space for itself (`RestorePointService._backup_volume_size`, `archive_volume_bytes`). Each one counts toward a namespace storage quota.

## Storage that doesn't enforce sizes

`STORAGE_ENFORCES_SIZE` (deploy setting, default `false`; Helm `storageEnforcesSize`; GitHub Variables per environment: `STORAGE_ENFORCES_SIZE` for production, `STAGING_STORAGE_ENFORCES_SIZE` for staging, `PUBLIC_STORAGE_ENFORCES_SIZE` for public hosted deploys) says whether the Agents' storage class (`AGENT_STORAGE_CLASS`, else `STORAGE_CLASS`; the API reads it as `STORAGE_CLASS`) holds a volume to the size it asks for. The API cannot read StorageClasses on a tenant cluster, so whoever deploys says so. While it is false, Platform Settings → Agent storage and the Organization card warn that sizes are not limits, and an Agent's Storage tile says it can store more. `GET /api/v1/platform/agent-storage-sizes/enforcement` and `OrganizationAgentStorageSizesRead.sizes_enforced` carry it.

On local-path the size is a label: the volume can fill the node's disk whatever it asks for, and it cannot be enlarged, so an Agent keeps the size its volume was created with.

## Invariants

- **Exactly one default, always enabled.** A partial unique index allows one default and a check constraint refuses a disabled one. The default can be neither disabled nor deleted (`409`), re-checked under the size's row lock so a delete can't race a default switch; making another size the default is how it changes, clearing the old default in the same transaction with every size row locked in id order. `is_default: false` is refused (`422`), and a size must be enabled before it becomes the default (`409`).
- **Whole gibibytes.** A size is a positive whole number of GiB, at most 1024Gi, so a volume claim requests exactly it (`5Gi`). The database checks both.
- **Names are unique, ignoring case and surrounding space** (`409`), held by a unique index on `lower(name)` when two saves race.

## Events

`platform.agent_storage_size.created`, `.changed` (one per field that moved; a default switch records both sides in one correlation) and `.deleted`, Platform scope, Security Audit. See [domain events](domain-events.md).

## Source map

| Concern | Authoritative source |
| --- | --- |
| Catalog model, validation | `../../api/domains/agent_storage_sizes/models.py` |
| Writes and their audit Events | `../../api/domains/agent_storage_sizes/repository.py` |
| Catalog rules | `../../api/domains/agent_storage_sizes/service.py` |
| Routes | `../../api/domains/agent_storage_sizes/routes.py` |
| Resolution for other domains | `../../api/domains/agent_storage_sizes/lookup.py` |
| An Agent's choice, the growth rule | `../../api/domains/agents/repository.py` (`set_agent_storage_size_with_event`) |
| Creating and enlarging the volume | `../../api/domains/agents/service.py` (`_ensure_volume`), `../../api/domains/agents/builders/common.py` (`build_pvc`) |
| Migrations | `../../api/migrations/versions/7d3c1b0e5a92_add_agent_storage_sizes.py`, `../../api/migrations/versions/9b4e2f6a1c83_let_organizations_choose_agent_storage_sizes.py` |
