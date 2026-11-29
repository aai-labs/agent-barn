# Agent Storage Sizes

## Read when

Read before changing the Agent Storage Size catalog, which storage sizes an Organization may choose, how an Agent's volume is sized, or what happens when a storage class does not enforce volume sizes.

## Role in the system

An **Agent Storage Size** is a named volume size from a catalog that Platform Administrators keep. It is separate from [Agent Sizes](agent-sizes.md) because what an Agent stores does not follow its CPU and memory: an Agent that clones repositories needs a large volume on a small container. Nobody types in custom values: a size is picked from the catalog. Delivered under AF-488.

## The catalog

- Stored in `agent_storage_sizes`: a unique `name`, `storage_bytes`, `enabled`, `is_default` and `sort_order`.
- The migration that created the table seeded **Standard** at 1Gi as the default, the volume every Agent had, so nothing changes until a Platform Administrator edits the catalog.
- `GET/POST /api/v1/platform/agent-storage-sizes` and `PATCH/DELETE /api/v1/platform/agent-storage-sizes/{id}`, behind `require_platform_admin`. A read-only API key of a Platform Administrator can list.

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
| Migration | `../../api/migrations/versions/7d3c1b0e5a92_add_agent_storage_sizes.py` |
