# Connection pooling

## Read when

Read before changing how anything connects to the application PostgreSQL server, adding code that depends on a database session, changing pool sizes, or deploying a new workload that uses the application database or shares its server.

## What sits where

Every application process reaches the application database through PgBouncer in **transaction mode**: a client keeps its connection to PgBouncer, and PgBouncer lends it a server connection for one transaction at a time. The pooler holds the limit on PostgreSQL connections; the processes no longer do.

| Who connects | How | Why |
| --- | --- | --- |
| API, Ingest, Memory runtime, Communications, credential gateway, Memory gateway, event worker, Sync Engine, activity review, every periodic job | PgBouncer (`DB_CONNECTION_URL`) | Ordinary short transactions |
| Alembic: the API chart's migration hook, `./run.sh`, `make migrate` | PostgreSQL directly | Migrations are not written for a pooler and run rarely; `api/migrations/env.py` uses `ALEMBIC_DB_URL` when it is set |
| Job engine (Hatchet), where it is installed | PgBouncer for its queries (`DATABASE_PGBOUNCER_URL`); PostgreSQL directly for its schema changes and pub/sub listeners (`DATABASE_URL`) | The engine's own split; see its [PgBouncer page](https://docs.hatchet.run/self-hosting/using-pgbouncer) |
| API test suite | PostgreSQL directly (Testcontainers) | It creates and drops databases |

Only the application server (`postgres-app`, the Compose `db` service) has a pooler. LiteLLM, Hindsight and Firecrawl each have a server of their own with one client and connect to it directly.

## What code may not do

A transaction-mode pooler gives the next transaction any server connection, so nothing that reaches the database through `DB_CONNECTION_URL` may depend on a session. PgBouncer's [feature table](https://www.pgbouncer.org/features.html) is the reference. In this codebase that means:

- **No session-level advisory locks** (`pg_advisory_lock`, `pg_try_advisory_lock`). Taken outside a transaction, the lock stays on a server connection that other clients then use: a second client can take it too, and it is never released. Use the transaction-level functions (`pg_advisory_xact_lock`, `pg_try_advisory_xact_lock`).
- **A lock that must outlive one statement is a transaction held open on its own connection.** The Agent lifecycle lock and the SharePoint sign-in lock (`api/domains/agents/repository.py`), the Sync Engine's per-connection lock (`api/domains/file_sync/repository.py`), the anomaly check lock (`api/domains/anomalies/repository.py`) and the subscription lock (`api/domains/subscriptions/repository.py`) all take a transaction-level lock in a session that does nothing else and stays open until the block ends, while the work runs in other sessions. PgBouncer keeps that client on one server connection for as long as its transaction is open, and PostgreSQL releases the lock when the transaction ends, however it ends. `api/tests/integration/test_connection_pooling.py` runs each of these through a PgBouncer with two server connections.
- **No session `SET`.** `SET LOCAL` inside a transaction is fine.
- **No `LISTEN`**, no `WITH HOLD` cursors, no temporary tables that outlive their transaction, no SQL-level `PREPARE`.

The driver is `psycopg2`, which sends no protocol-level prepared statements, so `max_prepared_statements` does not concern the application.

Each lock holder occupies one server connection for as long as it holds the lock, and the work under it needs a second. Many lifecycle operations at once can therefore fill the pool; the reserve below is the margin.

## Sizes

PostgreSQL's `max_connections` is 150 on every application server (`helmfile.yaml.gotmpl`, `postgres-app`; `compose.yml`, `db`), raised from its default of 100 as headroom: the pools below still decide how many backends run, and the spare slots cover a pooler rollout and the job engine.

| Setting | Value | Where |
| --- | --- | --- |
| Application database: pool + reserve | 50 + 10 | `helmfile.yaml.gotmpl` (`pgbouncer-app`), `compose.yml` (`pgbouncer`) |
| Job engine database: pool | 15 | `helmfile.yaml.gotmpl` (`pgbouncer-app`, where the engine is installed), `compose.yml` |
| Client connections PgBouncer accepts | 1000 | chart value `maxClientConn` |
| Each process's own pool to PgBouncer | 5 kept open, 35 more under load | `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` (`api/core/config.py`) |

A database's server connections never exceed its pool plus its reserve. The sum over the pooler's databases, plus what connects directly (the migration hook, the job engine's direct pools of about ten, operators), has to stay under `max_connections` less the three PostgreSQL reserves for superusers. A client that waits five seconds for a server connection is given one from the reserve; one that waits 120 seconds is disconnected with an error (PgBouncer's `query_wait_timeout` default).

A process's own pool only bounds how many of its threads talk to the database at once; it holds no PostgreSQL connections. An idle process keeps at most five client connections to PgBouncer, and PgBouncer closes server connections that stay unused for ten minutes.

## How it is deployed

`helm/pgbouncer/files/start.sh` writes PgBouncer's configuration from the environment and starts it. The chart and the Compose service both run that file, so both pool the same way.

- **Clusters:** the `helm/pgbouncer` chart, released as `pgbouncer-app` between `postgres-app` and `agentbarn-api`. The API chart's `dbConnectionUrl` names the pooler and `migrationDbConnectionUrl` names PostgreSQL, which only the migration hook receives (as `ALEMBIC_DB_URL`).
- **Local:** the `pgbouncer` Compose service. The containers' `DB_CONNECTION_URL` names it; `./run.sh` migrates directly. Host-run tools use the `DB_CONNECTION_URL` in `.env`, which is direct unless the developer points it at `PGBOUNCER_PORT`.
- **Image:** PgBouncer publishes no container image. Both run `edoburu/pgbouncer`, pinned by digest, with their own start script in place of the image's entrypoint.
- **Credentials:** PgBouncer checks clients with SCRAM against one role and password, and signs in to PostgreSQL with the same pair. They come from the values the PostgreSQL release already takes (`POSTGRES_APP_USER`, `POSTGRES_APP_PASSWORD`; `POSTGRES_USER`, `POSTGRES_PASSWORD` locally), held in the release's Secret, and written to a file readable only by the PgBouncer process at start. A role that is not that one, such as the job engine's `hatchet` role in clusters, is checked against the password PostgreSQL holds for it: PgBouncer reads it as the application's role (`auth_user`), so the pooler holds no copy and a change needs no restart. PgBouncer signs in to PostgreSQL as whichever role the client used, and that role's own connection limit (30) covers its pooled and direct connections together. The look-up itself uses a server connection from that database's pool.
- **One replica.** Each replica holds its own pools, so a second would double the server connections the release can open.

## Restarts

PgBouncer cannot hand its connections to a replacement, so a restart ends every client connection.

- **Rollout:** the new pod starts before the old one stops. The old pod's stop hook sends SIGINT: it accepts no new clients, lets each transaction in progress finish, drops idle clients and exits. Kubernetes kills it after `terminationGracePeriodSeconds` (60) if a transaction is still open, which ends that transaction; a lock held open longer than that is lost this way, as it would be if PostgreSQL restarted.
- **Clients:** every engine sets `pool_pre_ping`, so a pooled connection that was dropped is replaced when it is next used and the request never sees it. A transaction cut off by a kill fails once.
- **Both pods at once:** during a rollout the old and the new pod each have their pools, so the release can briefly ask PostgreSQL for more than its 60 connections. The old pod only holds what its unfinished transactions use.
- **A crash, or the one replica's node failing,** makes the database unreachable until the pod is back.

## Source map

| Concern | Source |
| --- | --- |
| PgBouncer configuration | `../../helm/pgbouncer/files/start.sh` |
| Cluster release | `../../helm/pgbouncer/`, `../../helmfile.yaml.gotmpl` (`pgbouncer-app`) |
| Local service | `../../compose.yml` (`pgbouncer`, `hatchet-lite`), `../../run.sh` |
| Application pool | `../../api/infrastructure/postgres/repository.py`, `../../api/core/config.py` |
| Migration connection | `../../api/migrations/env.py`, `../../helm/agentbarn-api/templates/migration-job.yaml` |
| Locks held across statements | `../../api/domains/agents/repository.py`, `../../api/domains/file_sync/repository.py`, `../../api/domains/anomalies/repository.py`, `../../api/domains/subscriptions/repository.py` |
| Contract test | `../../api/tests/integration/test_connection_pooling.py` |

## Change impact

A new workload on the application server needs a place in the sizes above before it ships. A new database behind the pooler is one more entry in the release's `databases`. Anything that needs a session (a listener, a session lock, a long-lived cursor) either connects to PostgreSQL directly and is counted there, or is rewritten to fit a transaction. Raising a pool means checking `max_connections` and the PostgreSQL pod's memory, which is sized per connection ([`helmfile.yaml.gotmpl`](../../helmfile.yaml.gotmpl), `postgres-app`).
