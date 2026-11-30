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

## A volume only grows

A Kubernetes volume claim can be enlarged but never shrunk. A size smaller than `provisioned_storage_bytes`, the default the Agent would follow included, is refused (`409`), checked under the Agent's row lock. An Agent whose volume has not been read yet has no such limit.

## Invariants

- **Exactly one default, always enabled.** A partial unique index allows one default and a check constraint refuses a disabled one. The default can be neither disabled nor deleted (`409`); making another size the default is how it changes, clearing the old default in the same transaction with every size row locked in id order. `is_default: false` is refused (`422`), and a size must be enabled before it becomes the default (`409`).
- **Whole gibibytes.** A size is a positive whole number of GiB, at most 1024Gi, so a volume claim requests exactly it (`5Gi`). The database checks both.
- **Names are unique, ignoring case and surrounding space** (`409`).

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
| Migrations | `../../api/migrations/versions/7d3c1b0e5a92_add_agent_storage_sizes.py`, `../../api/migrations/versions/9b4e2f6a1c83_let_organizations_choose_agent_storage_sizes.py` |
