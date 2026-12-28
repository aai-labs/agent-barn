# API Architecture

## Read when

Read before changing API composition, dependency injection, route/service/repository boundaries, tenancy, transactions, migrations, or API test infrastructure.

## Composition and layering

The API image has four HTTP composition roots. `../../api/api_app.py` serves organization and platform product routes at `/api/v1` on port 8000, the Agent Webhook ingress at `/agent-hooks/v1`, and the stable public provider webhook paths at `/communications/v1/webhooks/email/inbound` and `/communications/v1/webhooks/{connection_id}`. `../../api/internal_app.py` is the Internal API, for callers inside the cluster, on port 8001: Ingest for Agents at `/ingest/v1`, and Hindsight's settings at `/memory/runtime/v1` while `MEMORY_RUNTIME_SERVICE_KEY` is set. Each has its own application and credential, and no ingress routes the port. Routers go on the server whose callers use them: Agent- and service-facing routers on the Internal API, user- and provider-facing ones on the product API. The Agent artifact and workflow step routers are on both while Agents move from their product API addresses to `/ingest/v1/agent-artifacts/runtime` and `/ingest/v1/workflow-runtime/v1`; the addresses given to Agents still name the product API. `../../api/communications_app.py` serves the runtime-neutral Web Chat/Email delivery protocol and the compatibility Email inbound route at `/communications/v1` on port 8002; its lifespan maintains Email health, journal retention, and gateway-owned outbound delivery. `../../api/memory_app.py` serves Agent-authenticated memory requests at `/memory/v1` on port 8003. Each root attaches the shared Injector, while authentication and exposed routes remain boundary-specific.

The default dependency direction is:

```text
routes.py → service.py → repository.py → PostgresRepositoryDelegate
                     ↘ infrastructure adapters
```

- Routes authenticate, parse, delegate, and return.
- Services own business rules, permission-sensitive behavior, error translation, and cross-domain orchestration.
- Repositories own SQLModel/SQLAlchemy queries and persistence behavior.
- Infrastructure adapters own PostgreSQL, Kubernetes, email, provider HTTP clients, LiteLLM, OpenRouter, Prometheus, crypto, and related external concerns. Shipped communication-platform behavior belongs in `domains/communications/plugins/`, above those clients.

The product API gzips responses of 1,000 bytes or more for clients that accept it (`GZipMiddleware` in `../../api/api_app.py`). Event streams are never compressed. A response that must keep its `Content-Length`, such as an artifact download, sets `Content-Encoding: identity` to stay out of it.

Sync routes and dependencies share one request thread pool, so a call that blocks on an outside system holds a thread that every other sync request needs. The product API sizes it at startup to `API_THREAD_LIMIT` (default 100; AnyIO's own default is 40, which the Internal API keeps). On the Internal API, Ingest and Hindsight's settings route share those threads and one connection pool, and a settings read holds a thread and a database connection while it calls LiteLLM, so a slow LiteLLM can delay Ingest. Database sessions are opened per repository call, not per request, so a thread waiting on the cluster or Prometheus holds no connection and the limit can exceed the process's own [connection pool](connection-pooling.md#sizes) (5 kept open, 35 more under load). Outside calls therefore carry timeouts: every Kubernetes API call made through `../../api/infrastructure/kubernetes/client.py` that does not set `_request_timeout` gets a default (connect 5s, read 15s). Long-lived streams do not draw on the shared pool: the Agent log stream reads on its own limiter (`../../api/domains/agents/log_stream.py`), and its follow read returns to the caller after 15s without a line, sending a keepalive comment, so a closed tab releases its thread on the next write instead of waiting for the pod to log again. List pages read their Agents' health with one `GET /organizations/{organization_id}/agents/health` per poll rather than one `/healthz` per Agent: one cluster read for every pod's readiness, then the ready pods' healthz in parallel on a pool of their own, with a deadline after which a pod that has not answered reads as unreachable.

Nearby domains are the implementation template. Costs and Ingest intentionally differ from CRUD-shaped domains, while Agents has additional route, builder, artifact, and runtime files.

## Tenancy and authorization

Authentication builds `CurrentUserContext`; organization-scoped services derive the active organization from it. Organization-scoped routes carry the organization ID in the URL, generally as `/api/v1/organizations/{organization_id}/...`. Routes without an `organization_id` path parameter have no active Organization. Org-scoped access always requires a real persisted Membership — Platform Administrators receive no synthesized or implicit organization role, and an org-scoped request from a Platform Administrator without a Membership in that Organization is rejected the same as for any other user. Platform-only routes use the platform-admin dependency without resolving an active Organization. Platform administration routes live under `/api/v1/platform/...`.

The active Membership's fixed Organization Role is resolved through an immutable code-owned Permission mapping on each request. Organization Roles govern Organization, Membership, Template, Skill, and Organization-summary capabilities; protected Organization Owner recovery actions remain explicit governance invariants. Platform Administrators use platform routes and do not receive implicit Organization authority. Database-backed Agent Access Roles separately govern one Agent aggregate, while Organization Owner/Admin have implicit Agent Owner authority. Agent user-facing queries apply visibility in repositories before count and pagination, and Agent services use the shared authorization module for effective operations and action checks. Runtime Ingest, the runtime Communications protocol, public provider webhooks, and the Agent Memory gateway are separate non-user authentication boundaries. The memory gateway resolves one Agent and Organization from a per-start credential hash; its [feature contract](../features/agent-memory.md#use-the-memory-gateway) owns the visibility rules.

Tenant-sensitive reads generally return 404 when a resource is absent, belongs to another Organization, or is outside the caller's Agent Access visibility. A visible resource with a missing action Permission returns 403. Organization administration retains its documented 403 behavior. The integration contract is exercised in `../../api/tests/integration/test_cross_org_isolation.py`, `../../api/tests/integration/test_tenant_resolution.py`, and `../../api/tests/integration/test_agent_rbac.py`.

## Persistence and transactions

Most repositories reuse `../../api/infrastructure/postgres/repository.py`. Delegate operations open and commit a session per operation. A service workflow spanning several repository calls is therefore not automatically atomic; workflows requiring all-or-nothing behavior need an explicit repository transaction boundary.

Event-producing workflows use the Domain Events outbox boundary instead of extending the generic delegate. A domain-specific repository operation owns one SQLModel session and one commit for business state, one immutable `event_outbox_message` row, and one `event_delivery` row per intended Event Handler. The session-aware outbox staging interface stages rows inside that repository-owned session without committing or opening another session; routes must not receive database sessions.

Database records generally inherit UUID and timestamp fields from `../../api/infrastructure/postgres/models.py`. Schema evolution belongs in `../../api/migrations/versions/`; integration setup applies Alembic heads to a PostgreSQL test container.

## Startup data

The application lifespan ensures a bootstrap Platform Administrator, seeds built-in aai-cli skills, and seeds the global predefined template catalogue into the `platform_template` table. The system has no default Organization. Platform-owned resources are global resources, not Organization-owned rows: built-in skills use `organization_id = NULL` in the `skill` table, and predefined templates live in a dedicated `platform_template` table with no `organization_id` column. Agents pin a template via one of two mutually-exclusive FKs (`platform_template_id` or `agent_template_id`), enforced by a CHECK constraint. Platform-admin behavior must use the platform-admin seam rather than adding dependencies on an Organization. Changes to bootstrap entities can affect startup, tests, and predefined catalog behavior simultaneously.

Product API startup deliberately does **not** reconcile [Organization LiteLLM budgets](../features/costs.md#organization-llm-budgets). That runs as its own periodic job alongside cost sync and event-delivery reconciliation, so the API's readiness never depends on the proxy being reachable.

The artifact domain owns its three HTTP surfaces through the composed APIRouter
in `domains/artifacts/routing.py`. App composition includes only
`agent_artifacts_router` on the `/api/v1` product app; the domain includes management,
download and runtime routers internally. Each child router retains its own
explicit authentication dependencies; inclusion adds no shared user dependency.
Agent artifact machine routes live at `/api/v1/agent-artifacts/runtime` on port 8000
and derive one running Agent from a per-start capability. They remain excluded
from the public user API schema despite sharing the product app. Product
artifact routes reuse current `agent.read`/`agent.update` scopes. The shared
[artifact contract](../features/agent-artifacts.md) owns immutable file lifecycle.
The app-facing `/api/v1/agent-artifacts/{organization_id}/{agent_id}/{artifact_id}`
route is a capability-only byte proxy. The artifact service depends on the
`ArtifactStorage` boundary; the selected S3 adapter issues opaque provider-signed
authority and validates it by requesting the canonical private object without
service-key authorization. The API neither issues a second token nor interprets
provider signature/expiry fields. No storage endpoint is returned to clients.
Permission-checked link issuance remains on the human/runtime routes above.
Per-Agent data keys are encrypted in the durable bucket journal. The API adapter
selects the exact artifact owner/bucket credential, without shared credentials or
ambient identity fallback. The product API and artifact maintenance worker hold
private Garage management authority for asynchronous provisioning and recovery;
there is no separate provisioner workload. The
[per-Agent authority contract](../features/agent-artifacts.md#per-agent-storage-authority)
owns request lifecycle and credential boundaries.

## Testing

- Integration tests use the real FastAPI app and migrated PostgreSQL with additive Injector overrides.
- Unit tests cover services, repositories, parsers, builders, and infrastructure clients.
- API behavior tests follow the repository's Given/When/Then step style.
- Prefer `make check-api` and `make test-api`; Kubernetes integration has its separate target.

## Source map

| Concern | Source |
|---|---|
| Product API composition, public provider-webhook adapters, and Teams runtime webhook relay | `../../api/api_app.py`, `../../api/domains/communications/runtime_webhook_routes.py`, `../../api/domains/communications/teams_runtime_webhook.py` |
| Agent Webhook management and signed or token-authenticated ingress | `../../api/domains/agent_webhooks/`, `../features/agent-webhooks.md` |
| Immediate Agent Webhook dispatch and native scheduler admission | `../../api/domains/agent_webhooks/dispatch.py`, `../../api/domains/agents/scripts/agent-trigger-server.py` |
| Internal API composition and process entry | `../../api/internal_app.py`, `../../api/internal_main.py`, `../../api/start.sh` |
| Communications composition and process entry | `../../api/communications_app.py`, `../../api/communications_main.py` |
| Agent Memory composition and process entry | `../../api/memory_app.py`, `../../api/memory_main.py`, `../features/agent-memory.md` |
| Injector configuration | `../../api/core/utils.py`, `../../api/infrastructure/app.py` |
| Auth and tenant resolution | `../../api/domains/auth/utils.py`, `../../api/domains/auth/models.py` |
| Platform administration authority | `../../api/domains/platform_admin/service.py` |
| Permission and Agent authorization | `../../api/domains/rbac/catalog.py`, `../../api/domains/rbac/policy.py`, `../../api/domains/agents/authorization.py` |
| Shared persistence delegate | `../../api/infrastructure/postgres/repository.py` |
| Domain Event outbox persistence | `../../api/domains/events/`, `../features/domain-events.md` |
| Product analytics, the Installation identity, and the PostHog client | `../../api/domains/analytics/`, `../../api/infrastructure/posthog/`, `../features/product-analytics.md` |
| Communications diagnostics and recovery | `../../api/domains/communications/operations.py`, `../../api/domains/communications/routes.py` |
| Base database model | `../../api/infrastructure/postgres/models.py` |
| Migrations | `../../api/migrations/versions/` |
| Test app and database setup | `../../api/tests/conftest.py`, `../../api/tests/core/` |

## Change impact

When adding or moving a product router, update `../../api/api_app.py`; telemetry routes belong to `../../api/internal_app.py`, public provider-webhook adapters belong to the API, and the Web Chat/Email runtime communications protocol plus compatibility routes belong to `../../api/communications_app.py`. Agent-authenticated memory routes belong to `../../api/memory_app.py`; internal model/credential provisioning belongs to `../../api/internal_app.py` with a separate service key. When a schema changes, update the database model, API DTO where required, migration, integration tests, and corresponding UI Zod schema. When a workflow spans repositories, verify whether partial persistence is acceptable before relying on the default session-per-operation behavior. When a mutation produces a Domain Event, use a domain-specific transaction boundary and update the Domain Events feature guide if the envelope, delivery lifecycle, privacy rules, or excluded scope changes.

## Supported external API

The `/api/v1` product API accepts User session JWTs and User-owned Personal API Keys through the shared authentication dependencies. Keys resolve to the same `CurrentUserContext`; current Organization Membership, Agent Access, and Platform Administrator checks then apply. Read-only key mode is enforced before write handlers execute; `require_write_access` is the single rule, applied by HTTP method on REST routes and per tool on the [Agent Barn MCP Endpoint](../features/inbound-mcp.md), whose async route runs a stateless MCP session per request. Ingest, Communications, provider webhooks, the Agent Memory gateway (`memory_app.py`), and the internal memory settings route (`internal_app.py`) retain their protocol-specific credentials. The public schema, discovery endpoint, and developer guides are described in [`../features/public-api.md`](../features/public-api.md).
