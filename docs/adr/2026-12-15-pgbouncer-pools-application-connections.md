# PgBouncer pools the application's PostgreSQL connections

Status: Accepted
Date: 2026-12-15
Origin: maintainer decision; design session and local verification on 2026-12-15

The application database had no connection pooler: each of at least nine API-image processes kept its own SQLAlchemy pool of up to 60 connections and each of sixteen CronJob pods opened its own, against a server that allows 100. The maintainer decided that PgBouncer goes in front of the application PostgreSQL server; every application process now connects through it in transaction mode, and only migrations connect directly. Current behavior is in [connection pooling](../architecture/connection-pooling.md).

## Evidence at the time

- On `agent-farm-staging` the application held about 36 connections at idle on 2026-12-15, of `max_connections` 100. The possible total, were every process to fill its pool, was several hundred.
- Connections cost PostgreSQL memory: `helmfile.yaml.gotmpl` records four out-of-memory kills of a backend on production between 2026-11-09 and 2026-12-08 at about 40 connections under the old 512Mi limit, each of which restarted every connection.
- The [job engine](2026-12-15-hatchet-runs-platform-jobs.md) adds about 24 connections of its own to the same server.

## Choices made with the maintainer

- **Transaction mode for everything.** The search found no `LISTEN`, session `SET`, held cursors or lasting temporary tables in application code, and the driver (`psycopg2`) uses no server-side prepared statements. The three places that held a session-level advisory lock already kept one transaction open for as long as they held it, so they worked behind a transaction pooler by accident; they were changed to transaction-level locks so that it is by construction. A test showed what the accident protected against: the same lock taken outside a transaction was granted to a second client and never released.
- **One replica.** The maintainer chose one over two for now. A second replica would keep the database reachable through a pod failure, at the cost of splitting the server connections between two pools that cannot lend to each other.
- **The job engine goes through the pooler too**, by the maintainer's decision, using the engine's own support for it (Hatchet 0.83.5 and later); its schema changes and pub/sub listeners stay direct, as the engine requires.
- **A community image.** PgBouncer publishes none. `edoburu/pgbouncer` is pinned by digest and runs our start script, so the image supplies only the binary.
- **One role, from the existing secret values.** `auth_query` would have needed a new role on servers that already exist, for an application with a single database role.

## Consequences

- Code that reaches the database through `DB_CONNECTION_URL` may not depend on a session; the rule and its exceptions are in [connection pooling](../architecture/connection-pooling.md#what-code-may-not-do).
- PgBouncer is a single process in the path of every query. Its restart ends every client connection; a rollout drains first, a crash does not.
- The limit on PostgreSQL connections is now one number per database in the release's values, not a property of how many processes happen to run.
- 60 of the 100 connections belong to the application. Deploying the job engine to a cluster means giving its database a pool out of the remaining 40, which answers the "capped database on `postgres-app`" question in that [epic's log](../features/platform-jobs/CHANGELOG.md) only if the maintainers choose that server.

## Not verified at decision time

The chart has not run in a cluster; its container, configuration, drain signal and client recovery were exercised with Docker and Compose. The staging figures are the maintainer's measurements, not re-measured for this record.
