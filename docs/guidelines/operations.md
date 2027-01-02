# Development and operations

> **Naming note:** the product rebranded from Agent Farm to Agent Barn. Code and deployment identifiers were migrated in that rebrand (`agentbarn_*` metrics, `agentbarn.io` labels, `agentbarn-*` charts/releases/images). Only the Kubernetes namespaces deliberately keep the old name — `agent-farm` and `agent-farm-staging` — because renaming them would strand running workloads; treat those as stable identifiers, not branding. Rationale and layer-by-layer blast radius: [`../adr/2026-08-22-agent-barn-rebrand-with-frozen-namespaces.md`](../adr/2026-08-22-agent-barn-rebrand-with-frozen-namespaces.md).

## Local development

The [README quick start](../../README.md#quick-start) owns dependency,
configuration, start, and stop instructions. Its
[development section](../../README.md#development) covers the native service
topology.

The API keeps `fastapi[standard]` for its supported server/tooling dependencies.
`websockets` remains a transitive Uvicorn standard dependency; it is no longer an
API-owned provider-session requirement. Use `uv sync` with the committed lockfile
as in the README setup; native transport dependencies belong to the runtime images.

## Database migrations

Apply `c936d6bf47a1` then `e7193a28bf04` before deploying manifest-aware API processes. They add nullable image, legacy integer version and JSONB manifest columns. A legacy digest, integer version or missing manifest identifies an unknown snapshot until the next start. Downgrading both revisions drops these three columns and preserves the original digest column.

Revision `921deb774e01` joins staging's file-sync and workflow re-run histories
(`63c0e8364607` and `c7d4e2a91b58`) into one head. It has no schema or data
operations, and preserves both parent histories on upgrade and downgrade.

Revision `8675909cee82` joins the Web Chat refresh history (`3d7a9e2c5b14`) with
staging's activity review history (`c5a1e7d3b9f2`) into one head. It has no schema or
data operations, and preserves both parent histories on upgrade and downgrade.

Migration `b91a73e42c60` removes the unused global `aai-zoho-mail` built-in Skill
left behind by Zoho provider retirement. It runs automatically on upgrade and
does nothing on installations without that lineage (including new installs).
It preserves custom Skills and any built-in lineage still referenced by Agent
pins, Template/Override requirements, or fork provenance. The deleted retired
content is not recreated on downgrade.

The following migration, `c42e91b7a603`, removes only `zoho_mail`, `zoho_calendar`,
and `slack` from `required_providers` on all retained Skill lineages, published
versions, and drafts in every scope. This is a repair to historical provider
metadata after tool-provider retirement: content, assignments, version numbers,
fork provenance, timestamps, and other provider requirements remain unchanged.
It does not enable retired tool integrations or affect runtime-owned Slack
Communication Connections. Already-clean installations require no changes;
downgrade does not reconstruct removed requirements. These migrations complement
the credential cleanup in `a85f48650d6a`; removing a provider from code alone
does not retire database Skill metadata.

Migration `d72b85f19c40` gives existing verified non-platform, non-self-signup users
with no Membership an ordinary Organization and Owner Membership, using deployment
model/spend defaults and respecting the Organization creation limit. It is a one-time
data backfill; it leaves invitations, existing Memberships and self-signup accounts
unchanged. Downgrade retains created Organizations and Memberships to preserve user
work. It makes no external calls; existing reconciliation and first-Agent-key
provisioning apply. See [Identity and Organizations](../features/identity-and-organizations.md#organization-creation-and-membership-flows).

Migration `b7e4c19a2d58` gives every Slack Connection with a filled **Allowed bots** list
the Bot access policy Allowlist, so those Agents keep answering the same bots. Every other
Slack Connection stays Off, which is not stored, and keeps ignoring bots. All Slack
Connections move to `schema_version` 3. API replicas still on the previous image can't read a
Connection the migration changed until they are replaced. Downgrade removes the policy, and
keeps a list only under Allowlist on a Hermes Agent that isn't a Bot, the only place the
previous release enforces one. See
[Mention gating](../architecture/runtime-and-deployment.md#mention-gating).

Migration `f4a61c8e27d3` turns Bot access on for every Slack Connection with no stored
policy: Allowlist when it has Allowed bots, else Open. Off wasn't stored before, so a
Connection someone had set to Off opens too. A stored Open or Allowlist is unchanged. The
policy is now always stored. A running Agent answers bots only after a restart. Until every
API replica runs this release, the previous one refuses
[chat grants](../features/chat-grants.md#only-chosen-people) for a Connection on Open.
Downgrade turns Open back to Off, one someone chose included, and keeps Allowlist.

Migration `e7a3c9b1d5f2` requests artifact storage for every live Agent that has no
`artifact_bucket` row, which is every Agent created before Agent creation requested it.
It is a one-time data backfill: it writes PENDING rows only, makes no Garage calls, and
skips Agents that already have a row in any state. It does not read
`ARTIFACT_S3_ENDPOINT_URL`. Without `AGENT_TOKEN_ENCRYPTION_KEY` it logs a warning and
requests nothing; those Agents keep the **Provision** action. The
artifact maintenance pass then provisions up to 100 buckets per pass (every ten minutes
in Kubernetes, where `artifacts.purgeEnabled` must be on; every ten seconds in Compose).
Where storage is not configured the rows wait unused. Downgrade removes only the
requests it wrote that maintenance has not yet attempted; attempted, failed and ready
ones stay, because their buckets and keys may already exist. See
[Agent artifacts](../features/agent-artifacts.md#per-agent-storage-authority).

```bash
make migrate          # upgrade the configured database to head
make makemigrations   # autogenerate a revision after prompting for its message
make rollback         # downgrade the configured database by one revision
make merge-heads      # create a merge revision only when multiple heads exist
```

`make migrate`, `make rollback`, and `make makemigrations` require the database
at `DB_CONNECTION_URL` to be running and reachable. Alembic connects to PostgreSQL
itself, never through [the pooler](#connection-pooling-pgbouncer): when
`DB_CONNECTION_URL` names PgBouncer, set `ALEMBIC_DB_URL` to the direct URL for the
command. Do not put `ALEMBIC_DB_URL` in `.env`: the test suite loads that file and would
migrate the database it names. Migrate to the current head
before autogenerating a revision. `make merge-heads` operates on revision files
and does not require a database.

Schema changes require a migration under `../../api/migrations/versions/`.
Alembic autogeneration excludes only reflected, unmapped `driver_key_encrypted`, `ingress_lease_owner`, and `ingress_lease_expires_at` columns on `communication_connection`, through `api/migrations/autogenerate.py`. This prevents accidental contraction while older deployed readers/writers remain. After the [native rollout cutoff](#native-runtime-gateway-rollout), remove the guard with an explicit contraction migration. Other schema differences remain visible.

Review generated migrations before applying them and run the migration check
listed in [`testing.md`](testing.md#verification-commands). Deployment runs
Alembic through the API chart migration hook described in
`../architecture/runtime-and-deployment.md`.

## Checks and tests

Testing and verification commands live in [`testing.md`](testing.md).

## Agent reviews of pull requests

`../../.github/workflows/agent-review.yml` asks the PR Reviewer Agent on
`agentbarn.k8s.aai-labs.com` to review pull requests into `staging`. It runs
`../../api/request_agent_review.py`, which calls the Agent's
[Agent Webhook](../features/agent-webhooks.md). The Agent posts its findings as
comments on the pull request.

- **When:** once when a pull request opens or leaves draft. Later pushes do not
  start a review. To review the latest commit, add the `agent-review` label; to
  ask again later, remove it and add it back. Drafts, forks (GitHub gives them
  no secrets) and other target branches are skipped, with or without the label.
  GitHub does not run the workflow while the pull request has merge conflicts.
- **Once per commit:** the webhook's `event_id` is the repository, pull request
  number and head commit, so re-running the job or adding the label again on the
  same commit starts nothing new.
- **Advisory:** the job passes once the Agent accepts the request (`SUBMITTED`)
  and does not wait for the review, so a passing job does not mean the review
  finished. `ci-gate` does not depend on it; do not make it a required check.
- **When it fails:** the job log gives the reason. If the Agent did not take the
  job, for example because it was stopped, retry the invocation from the
  webhook's history in Agent Barn. Re-running the job does not retry it.
- **Setup:** the Agent needs a GitHub credential that can comment on this
  repository's pull requests, a read-only Jira credential, and its own Agent
  Webhook for this repository in `token` mode. Store the webhook's URL as the
  GitHub Actions variable `AGENT_BARN_WEBHOOK_URL` and its token as the secret
  `AGENT_BARN_WEBHOOK_SECRET`. Create the `agent-review` label to allow repeat
  reviews. After rotating the token, update the secret.

## Deployment shape

The deployable services have independent Helm charts. `../../helmfile.yaml.gotmpl` controls release ordering, and `../../.github/workflows/deploy.yml` builds images and applies Helmfile. Read `../architecture/runtime-and-deployment.md` before changing runtime images, agent Kubernetes resources, chart wiring, migrations, or deployment order.

Before any sync, `deploy.yml` renders every release with `helmfile template` and runs `api/scripts/check_admission.py`, which dry-runs each pod template as a Pod in the target namespace. Pod admission (the namespace LimitRange, for instance a minimum memory request per container: 48Mi on staging, 64Mi on prod) applies to Pods, not to the StatefulSets and Deployments that create them, so the workload alone passes a server dry run while its pods are refused. Any rejection fails the deploy before anything changes. An exceeded ResourceQuota only warns, since the dry run counts the pods the rollout replaces. The postgres releases and monitoring are `atomic`: a sync whose `--wait` fails rolls that release back to its last good revision rather than leaving a StatefulSet without its pod. Garage is not: its release sets `wait: false` so a first install can finish before cluster-init, and atomic would force the wait.

LiteLLM uses a non-overlapping rolling update (`maxSurge: 0`, `maxUnavailable: 1`): the namespace quota cannot accommodate its old and replacement 2Gi pods at once. Upgrades briefly interrupt the proxy while Kubernetes replaces the pod; do not restore the default surge behavior unless the quota is increased first.

### LiteLLM salt key

LiteLLM's model store is on (`store_model_in_db: true`), so model routes the API registers persist in LiteLLM's database with their provider keys encrypted under `LITELLM_SALT_KEY`. The chart keeps the salt in its own `litellm-salt` Secret because the API reads the `litellm` Secret.

- Generate one value per environment with `openssl rand -hex 32` and add it before the deploy that introduces it: GitHub secrets `LITELLM_SALT_KEY` (k3s), `STAGING_LITELLM_SALT_KEY` (staging) and `PUBLIC_LITELLM_SALT_KEY` (public), and `.env` locally. Helmfile fails with `LITELLM_SALT_KEY is required` without it.
- Adding it does not affect running Agents: LiteLLM stores virtual keys as hashes, not encrypted.
- Never change it. LiteLLM cannot decrypt stored provider keys under a different value. If it was changed, restore the previous value; otherwise every stored provider key must be saved again so LiteLLM re-encrypts it.
- The config-file OpenRouter route (`OPENROUTER_API_KEY`) stays at `order: 2` and is rendered only while that key is set. LiteLLM sends requests to the lowest-order healthy route, so a healthy database route at `order: 1` is used instead.

### LiteLLM price list

The chart and Compose set `LITELLM_LOCAL_MODEL_COST_MAP=true`, so LiteLLM uses the price list bundled in its image, at startup and on scheduled or admin reloads. Without it, LiteLLM downloads the list from BerriAI's `main` branch at every start. The list therefore changes only when the LiteLLM image tag changes.

### LiteLLM model routes

`python -m api.scripts.repair_llm_provider_routes` rewrites the LiteLLM route of every model, on every keyed connection but OpenRouter, that LiteLLM lists differently from what the API builds from the stored model and key, and removes the connection's routes with no model ([LiteLLM routes](../features/llm-providers.md#litellm-routes)). It takes each connection's lock and is dry-run by default, printing how many routes differ per connection; `--apply` rewrites them. It exits non-zero when LiteLLM can't be read or updated for any connection.

The `agentbarn-api` chart runs it with `--apply` on every install and upgrade, as the plain Job `<release>-llm-provider-route-repair-<revision>` (`helm/agentbarn-api/templates/llm-provider-route-repair-job.yaml`), so routes written before a change to how routes are built, such as AF-484 adding `additional_drop_params`, are rewritten by the next deploy. It runs in its own pod with `worker.resources` and stops after `llmProviders.routeRepair.activeDeadlineSeconds`.

- Like the [Business Action backfill](#business-action-backfill), it is not a Helm hook, so `--wait` neither waits for it nor fails the deploy when it fails, and the next upgrade deletes the previous revision's Job. Its log lists each connection and its count: `kubectl -n <namespace> logs job/<release>-llm-provider-route-repair-<revision>`.
- To re-run it, redeploy, or run the command dry or with `--apply` in the `agentbarn-api` pod. `llmProviders.routeRepair.enabled: false` turns the Job off.

### OpenRouter key

The OpenRouter key is saved by a Platform Administrator in Platform Admin settings. `OPENROUTER_API_KEY` is optional: while it is set, LiteLLM keeps a config-file route with it and the API falls back to it until a key is saved. A new environment leaves it unset and has no OpenRouter key until one is saved.

Moving an environment off the GitHub secret needs a Platform Administrator of that environment and someone who can edit the repository's Actions secrets:

1. Deploy as usual with the secret still set. Agents keep using it through LiteLLM's config-file route.
2. The Platform Administrator opens Platform Admin settings at `/dashboard/platform/settings` on the environment's web app (`STAGING_WEB_APP_URL` for staging, `WEB_APP_URL` for k3s, https://cloud.agentbarn.dev/dashboard/platform/settings for public), pastes the key under OpenRouter and saves. OpenRouter checks the key and LiteLLM switches to it at once; the page then shows its last four characters.
3. Once staging and k3s both show a saved key, delete `OPENROUTER_API_KEY` at https://github.com/aai-labs/agent-barn/settings/secrets/actions. Both environments read that one secret. Once public shows a saved key, delete `PUBLIC_OPENROUTER_API_KEY` there too.
4. The next deploy of each environment renders LiteLLM without the config-file route, and the page no longer reports the environment key as configured.

Deleting a secret before step 2 leaves LiteLLM with no OpenRouter route, so every Agent call fails until a Platform Administrator saves a key. Locally, `OPENROUTER_API_KEY` in `.env` is optional and works the same way.

## Public signup configuration

Configure public self-signup in **Platform settings → Signup & trials**. Sign-up grants the
Free Tier, so it also needs Free offered (**Tiers**, the **Offered** switch); the migration
that made Free the trial offered it wherever self-signup was already on. The trial's credit
and Agent limit are Free's: edit them in either section. New installations default to
signup disabled and Free not offered. A Platform Administrator must keep Free's credit
positive while signup is on. These settings take effect without redeployment and are
audited. They are no longer read
from environment variables, Helm values, or GitHub Variables. Google OAuth and the
shared Telegram bot still require deployment credentials as described in
[Trial onboarding](../features/trial-onboarding.md#trials).

## Local Communications reload

Compose and `make dev-api` / `make dev-communications` run the Communications
gateway with a five-second graceful shutdown timeout. Its persistent runtime
control streams otherwise keep Uvicorn waiting indefinitely during a code reload,
leaving accepted Web Chat messages queued. After the timeout, open streams are
cancelled and runtimes reconnect; PostgreSQL retains pending deliveries. If an
already running local gateway is stuck, recreate it with
`docker compose up -d --no-deps communications` to load these launch flags.

## Local egress proxy

`./run.sh` and Compose start the egress proxy (`api/egress_main.py`) as the
`egress-proxy` service. Its published `EGRESS_PROXY_PORT` defaults to 3128; its
health and metrics port, 8003, stays inside the container. It does not reload on code
changes, because each restart ends every connection it carries. After changing it, run
`docker compose restart egress-proxy`. `make dev-api` does not start it; with host-run
API processes, start it with `docker compose up -d egress-proxy`.

## Agent Memory deployment

The gateway runs from the API image as `api.memory_main:app` on port 8003, with
access logging disabled so client paths cannot enter logs. `make dev-api` starts
it alongside the other HTTP processes; `make dev-memory` runs it separately.
For local use set `HINDSIGHT_BASE_URL` to the backend root and `HINDSIGHT_API_KEY`
to its shared API key. Compose starts the gateway; the optional local backend is
enabled separately with the `local-hindsight` profile.
`./run.sh` includes the `memory` service. Its published `MEMORY_PORT` defaults
to 8003; set a distinct port if the product API or another local service uses it.
An Agent needs no messaging connection to view saved memories. A missing bank
returns an empty list, while an absent gateway or unconfigured/unavailable
Hindsight backend produces an unavailable error, including for a new Agent.

To use the local backend, configure these values in the ignored `.env`:

```dotenv
COMPOSE_PROFILES=local-hindsight
HINDSIGHT_BASE_URL=http://hindsight:8888
HINDSIGHT_DB_PASSWORD=<generated URL-safe password>
HINDSIGHT_API_KEY=<generated API authentication key>
HINDSIGHT_LITELLM_API_KEY=<dedicated budgeted LiteLLM virtual key>
MEMORY_LITELLM_KEY_HASHES=<SHA-256 of that virtual key>
```

Initially use a virtual key restricted to `openrouter/openai/gpt-4.1-mini`, with no
Organization team assignment. Keep its hash alongside any retired hashes in
`MEMORY_LITELLM_KEY_HASHES` for cost attribution. `./run.sh` starts the backend
when that profile is enabled. To start it on an already running stack:

```bash
docker compose up -d hindsight-db hindsight memory
docker compose up -d --no-deps api worker communications
```

The local backend uses the pinned Hindsight image and attribution bridge, with
control plane disabled and API authentication enabled. Its Postgres 18 database
has pgvector, an isolated storage network, and its own named volume; neither
backend nor database publishes a host port. The LiteLLM model key and database
password are blanked in the shared application environment, and only the
gateway receives the backend authentication key. Stop preserves database data.
Backups and tested restores remain deferred.
The product API lists an Agent's saved memories through the gateway's separate
viewer under `/memory/view/v1`, addressed by `MEMORY_VIEW_BASE_URL`. `make dev-api`
points it at `localhost`, Compose at the `memory` service, and the chart at the
`<release>-memory` Service; override it only when the gateway lives elsewhere.
The viewer authenticates a short-lived capability signed with the platform signing
key, which the gateway already receives from the shared API Secret; no additional
Hindsight or Kubernetes credential reaches the product API.
Opted-in starts configure Hermes and OpenClaw for automatic recall and retain
alongside native memory. Rebuild the runtime base images to install the pinned
Hindsight clients/plugin before using this integration, then restart opted-in
Agents so they receive the current configuration and fresh credentials. Runtime
startup waits briefly for authenticated gateway health before loading the plugin;
native memory remains available when the gateway is unavailable.

The memory command and save/recall instructions are API-owned runtime configuration too.
After deploying an instruction change, use the normal Agent **Update** or stop/start
flow for existing opted-in Agents, in batches to limit interruption. A deployment
alone does not refresh their running configuration. Verify a shared-save request
in a fresh conversation: the writer must report acceptance, then the fact must
appear in Organization Memory after asynchronous extraction. A restart preserves
private memories; it does not publish them to Organization Memory. Also verify
an explicit recall of a known fact from a currently granted source Agent. Grant
changes themselves apply on the next search and require no restart.

Helmfile always deploys the backend and gateway. For an operator-run deployment,
provide `HINDSIGHT_DB_PASSWORD`, `HINDSIGHT_API_KEY`, and
`MEMORY_RUNTIME_SERVICE_KEY` in `.env.deploy`, using distinct values, then run
`./deploy.sh`. CI reads the same three credentials from GitHub Secrets:
`STAGING_HINDSIGHT_DB_PASSWORD`, `STAGING_HINDSIGHT_API_KEY`, and
`STAGING_MEMORY_RUNTIME_SERVICE_KEY` for staging; the unprefixed names for
production; and `PUBLIC_`-prefixed names for public releases. Missing secrets fail
deployment before syncing releases; they are never generated or recovered from
Kubernetes automatically. The runner validates them with
`api/scripts/provision_memory.py` and uses a temporary mode-0600 file.

When moving an existing deployment to GitHub Secrets, preserve the current
values from its database/backend Secrets (or the legacy
`agentbarn-memory-bootstrap` Secret). Changing a PostgreSQL Secret does not change
an initialized database's password. Keep the original credentials until an
explicit rotation is performed. Legacy bootstrap Secrets are no longer read or
written by deployment.

Hindsight's `pre-install,pre-upgrade` LiteLLM key Job follows the same pattern as
the `agentbarn-api` key Job: wait for LiteLLM, delete the previous key by alias,
call `/key/generate`, then create or update a Kubernetes Secret. The alias is
`agentbarn-hindsight`; `hindsight-litellm-key` stores its `LITELLM_API_KEY` and only
the Hindsight backend references it. The hook uses the existing LiteLLM Secret
and selected tenant ServiceAccount, which needs Secret `get`/`create`/`update`.
The runner no longer generates LiteLLM keys or executes code inside its pod.

The key is recreated on every Hindsight install or upgrade, including a repeated
deployment of the same commit. A release-revision annotation rolls the backend
to load the new key. It has no Organization team, never expires, and has
no key-level budget limit. It is used for bankless startup verification;
Organization processing retains its runtime-team keys and budget enforcement.
Like the application key hook, it allows the proxy's configured models; the
Platform Memory setting selects the model Hindsight uses.

A separate `hindsight-litellm-hashes` Secret contains only the active key's SHA-256
hash and all retained platform-key hashes. The hook carries old hashes forward
for late/replayed cost attribution. Deployments first sync Hindsight and its
transitive dependencies, load those hashes, then sync the other releases without
rerunning Hindsight's hook. The API and memory gateway receive only these hashes,
never the platform key. This ordering is shared by `deploy.sh`, `deploy.yml`, and
`deploy-public.yml`.

Optional repository variables `MEMORY_DEFAULT_MODEL` and
`MEMORY_LITELLM_KEY_HASHES` (with `STAGING_` or `PUBLIC_` counterparts) select the
initial model and seed retired hashes when recovering deployment state. The
model defaults to `openrouter/openai/gpt-4.1-mini`. Database/backend/settings
credential rotation remains an operator action: update GitHub Secrets and the
underlying database/backend credentials consistently.

This adds `postgres-hindsight` (pgvector/PostgreSQL 18, its own 10Gi PVC) and
Hindsight 0.10.2. Only its API port 8888 is exposed, as ClusterIP; its control
plane is off and API authentication is mandatory. The gateway gets the auth key
through one Secret key reference. The product API holds no Hindsight auth key. A separate
`MEMORY_RUNTIME_SERVICE_KEY`, distinct from `HINDSIGHT_API_KEY`, is provided only
to its internal settings listener and the Hindsight bridge; worker and Agent
pods receive neither.
Rotating `HINDSIGHT_API_KEY` through Helmfile rolls Hindsight and the gateway
through their Secret/auth checksums. Rotating `MEMORY_RUNTIME_SERVICE_KEY` rolls
Hindsight and the product API through their Secret/settings-key checksums.
With a manually managed Secret, restart Hindsight and the gateway after rotating
the Hindsight auth key; restart Hindsight and the product API after rotating the
settings key. Environment variables are read at boot.

Hindsight uses a dedicated platform key for bankless startup verification.
Bank operations resolve an encrypted Organization key on its runtime LiteLLM
team through the internal settings listener. Apply migration `f69a2e0c847d` before deploying
this bridge; keep `AGENT_TOKEN_ENCRYPTION_KEY` stable so existing memory keys
remain decryptable. Apply migration `f03a9c61d872` for the memory-key cleanup
journal. The existing `llm-budget-reconciler` job retries up to 20 remote key
revocations per pass; `make reconcile-llm-budgets` runs the same cleanup locally.
Only hashes are journaled, so cleanup also works after an encryption-key change.
Do not rotate `AGENT_TOKEN_ENCRYPTION_KEY` without migrating encrypted values:
decryption failures return 503 and preserve the existing record. Deliberately
blocked LiteLLM keys also return 503; unblocking requires an operator action.
A confirmed missing key or mismatched team assignment is repaired on settings
refresh, while transient proxy failures never trigger new key issuance.
If both database journaling and remote revocation are unavailable after issuance,
use LiteLLM's `agentbarn_memory` metadata to identify and revoke the orphan;
distributed issuance cannot guarantee cleanup during simultaneous outages.
The internal listener uses the API workload's existing LiteLLM master access
to provision these keys; the Agent gateway needs neither master nor encryption
credentials.
`openrouter/openai/gpt-4.1-mini` is the initial default; Platform Admins can
choose subsequent models in Platform Settings → Agent Memory. Do not share this key with Agents or attach it to
an Organization team. The chart runs a pinned startup bridge that sends each
operation's canonical bank as the model request's `user` field; the existing cost
job attributes LiteLLM's billed calls to that Organization without reading
Hindsight traces. Deployment loads the current key's SHA-256 hash through the hook-generated
`hindsight-litellm-hashes` Secret into `MEMORY_LITELLM_KEY_HASHES`. The hook retains
retired hashes so late/replayed calls keep their attribution. Only hashes,
never the platform key, enter the API's shared Secret.

For a locally operated Hindsight instance, run `helm/hindsight/files/start_hindsight.py`
with the pinned image's Python, external database, OpenAI provider, and normal
Hindsight auth/LLM environment. Set `MEMORY_LITELLM_KEY_HASHES` in `.env` to the
SHA-256 of its dedicated LiteLLM key. The standard upstream entrypoint does not
install our bridge and cannot attribute memory spend per Organization.

The enabled gateway chart requires attribution key hashes. Keep the existing
cost-sync job (every 15 minutes) and LLM-budget-alerts snapshot job (every
5 minutes) running. All Organizations need a successful cost sync and a current
runtime snapshot before retain/reflect become available. Locally the
[jobs worker](#job-engine) that `./run.sh` starts runs both on the same schedules
(`cost-sync` and `llm-budget-alerts`); restart it with `make jobs-up` after changing
their environment. Host-run setups also need cost sync
on its schedule (`cd api && uv run python -c "from api.domains.costs.sync import main; main()"`). See
[Costs](../features/costs.md#organization-llm-budgets) for freshness
requirements, 429/503 behavior, and the observed-spend limitation. The gateway
uses persisted accounting and needs no LiteLLM master key or Kubernetes credentials.

When memory is enabled, the chart deploys `agentbarn-api-memory-purge` every five
minutes with `Forbid` concurrency and a 280-second pod deadline. It holds only the
product database URL and Hindsight auth key, mounts no kubeconfig, and disables
service-account token mounting. Keep it running while tombstones remain; disabling
the optional release pauses physical cleanup.

The UI chart's ingress also sends `/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server` on the UI host to the API Service (chart 0.7.0), so MCP apps find the OAuth metadata; other `/.well-known` paths stay with the UI. Both metadata documents and every OAuth URL use `MCP_PUBLIC_BASE_URL`, or `WEB_APP_URL` when it is empty.

`MCP_PUBLIC_BASE_URL` is optional. Helmfile reads it from the environment into the API chart's `mcpPublicBaseUrl` (chart 0.25.0), which the chart Secret passes to the API pods; `.env.spec` and `.env.deploy.spec` list it commented out. Set it only when AI apps must reach the install at an address other than `WEB_APP_URL`, and route `/api` and the two `/.well-known/oauth-*` paths on that host to the API Service, as the UI host does. `deploy.yml` and `deploy-public.yml` don't pass it, so staging and production use `WEB_APP_URL`. Changing it changes every Organization's MCP Endpoint URL and the OAuth issuer that apps are given.

The chart always deploys `agentbarn-api-oauth-purge` hourly with `Forbid` concurrency
and a 280-second pod deadline. It holds only the product database URL and disables
service-account token mounting; see [Connected Apps](../features/connected-apps.md#cleanup).

For local operation, schedule `make purge-agent-memory` with `DB_CONNECTION_URL`,
`HINDSIGHT_BASE_URL`, and `HINDSIGHT_API_KEY`. Repeating runs after a failure or
restart is safe. The cleanup/repair launchers supply inert creation-budget defaults
because they never create Organizations or Agents; no deployment budget settings or
user-authentication credentials are required. Inspect `agent_memory_purge.last_error`, `attempts`,
`next_attempt_at`, and `last_cleaned_at` for progress without reading memory content.
The [deletion contract](../features/agent-memory.md#deletion-cleanup) owns retry
leases, runtime limits, and hourly sweeps for previously accepted Hindsight work.
Downgrading `a63e8c941d20` drops pending cleanup; it cannot restore removed grants.
Complete cleanup before retiring this table/job. Backups and restore work are
deferred in the [delivery log](../features/agent-memory/CHANGELOG.md).

When upgrading from shared writes tagged with `agent:<id>`, repair each affected
Organization using `uv run --project api python -m api.domains.agent_memory.retag_shared
<organization_id>` from the repository root with `HINDSIGHT_BASE_URL` and
`HINDSIGHT_API_KEY`. Stop shared writes and let outstanding extraction and consolidation work
finish before this one-time repair. Repeat the command after any earlier
extraction work finishes. It reports document
counts only. The [memory upgrade contract](../features/agent-memory.md#upgrade-legacy-shared-ownership-tags)
owns tag replacement and observation invalidation. This does not require a
Postgres schema migration.

Run `make check-memory` with Helm installed to validate both enabled and disabled
renders without connecting to a cluster. The API CI workflow runs the same check.

### Operating Platform Agent Memory model settings

Apply migration `d83f291bc7a0` before deploying the settings API. Deploy both
bridge files (`start_hindsight.py` and `memory_model.py`) and set
`AGENTBARN_MEMORY_SETTINGS_URL` to the API workload's internal port 8004
`/memory/runtime/v1/model` endpoint. Set `MEMORY_RUNTIME_SERVICE_KEY` to a
separate random credential and supply it to the bridge as
`AGENTBARN_MEMORY_SETTINGS_KEY`; never reuse Hindsight's API auth key. Compose and Helm supply the internal URL. Existing backends need one
restart to install the bridge; subsequent settings changes need none. The
endpoint is absent from the public product API and is not published by Compose
or routed through ingress. The API workload receives only the settings key
through an explicit Secret reference; Agent pods do not.

Set `MEMORY_LITELLM_ACTIVE_KEY_HASH` when retaining multiple attribution hashes.
The Hindsight hook writes it to the hash Secret and deployment loads it; Compose
operators supply it in `.env`. With a single hash the API infers the active one.
Settings saves expand only that key's model allowlist and preserve prior models,
budgets, and spend. On key rotation provision the persisted model, startup
fallback, and models needed by in-progress operations on the new key. Keep
retired hashes for delayed cost attribution.

The Playbook Extraction model is chosen at Platform Settings. Until then the API and worker use
`PLAYBOOK_DEFAULT_MODEL` (`openrouter/openai/gpt-4.1-mini` when unset); Compose reads it from `.env`,
and Helm deployments use the default. The worker calls LiteLLM directly for these runs, so its
Deployment and Compose service receive `LITELLM_BASE_URL` like the API, and the Compose worker also
receives `MEMORY_VIEW_BASE_URL` to read long-term memories (Helm supplies it through the API Secret).

The decision model is chosen at Platform Settings. Until then the API uses `DECISION_DEFAULT_MODEL`
(`openrouter/typesafe/jev-1.14` when unset), `<slug>/<model_id>`; choose one whose connection has
platform features on and, off OpenRouter, stores it, and that connection then can't turn them off.
Compose reads it from `.env`, and Helm deployments use the default. Decision calls use LiteLLM's System One route, which needs LiteLLM v1.104.3 or later.
A Compose deployment that set `DECISION_MODELS` keeps it set in `.env` until migration `870d30e44441`
has run: the migration reads it once to turn the saved name into its slug, and stops if the saved
name isn't in it or the default map. After that the variable is no longer read and can be removed.
Data-collection and zero-data-retention preferences for these calls are set on the OpenRouter account;
see [`../features/decisions.md`](../features/decisions.md#data-retention).

Set `MEMORY_DEFAULT_MODEL` in `.env` (Compose) or `.env.deploy` (Helmfile) to
customize the initial model. Both deployments use that one setting for the API
default and Hindsight startup model. When using charts directly, set API
`memory.defaultModel` and Hindsight `llm.model` to the same value. It may name a
model of any connection, `<slug>/<model_id>`; choose one whose connection has
platform features on and, off OpenRouter, stores it, since LiteLLM serves only the
models a connection stores. While it is the model in force, that connection's
platform features can't be turned off, the connection can't be deleted and the
model can't be removed ([LLM Providers](../features/llm-providers.md#provider-access)). The same holds
for `PLAYBOOK_DEFAULT_MODEL`. Gateway outages
retain the last known selection,
or the startup model before the first successful fetch. A schema downgrade drops
the persisted choice.

### Integrating Agent Memory with staging spend limits

Migration `e94b17c62a30` joins the memory and self-service spend-limit histories.
Existing local databases can upgrade in place; applied memory revisions are kept
rather than squashed, preserving saved records, grants, and development data.
Migration `e81c2a97b4f3` also joins the memory team-key history with staging's
Personal API Keys history. Run migrations before restarting API processes after integrating staging. Both
`ORGANIZATION_DEFAULT_LLM_BUDGET_USD` and `AGENT_DEFAULT_LLM_BUDGET_USD` are required;
set them before startup.

## Organization LLM budgets

Every Organization has a Spend Ceiling, set by a Platform Administrator through
`PUT /platform/organizations/{id}/llm-budget`; beneath it the Organization's Owners and
Admins set a lower limit of their own, a default for their Agents, and a limit per
Agent. The behaviour contract is in
[Costs](../features/costs.md#organization-llm-budgets).

Two deployment settings are **required** — the API, its worker, the jobs worker and the
migration job all refuse to start without them:

| Setting | Meaning |
| --- | --- |
| `ORGANIZATION_DEFAULT_LLM_BUDGET_USD` | The ceiling a new Organization starts with. The migration that introduced it also gave it to every existing Organization that had none. |
| `AGENT_DEFAULT_LLM_BUDGET_USD` | The limit an Agent is held to until its Organization sets a default or the Agent its own. Must not exceed the Organization default. |

Deploys read them from repository variables, following the usual prefixes:
production uses the names above, staging `STAGING_ORGANIZATION_DEFAULT_LLM_BUDGET_USD` /
`STAGING_AGENT_DEFAULT_LLM_BUDGET_USD` (falling back to the production ones when unset),
and the public deployment `PUBLIC_ORGANIZATION_DEFAULT_LLM_BUDGET_USD` /
`PUBLIC_AGENT_DEFAULT_LLM_BUDGET_USD`. They reach the chart's
`organizationLlmBudgets.defaultOrganizationUsd` / `defaultAgentUsd` through
`helmfile.yaml.gotmpl` and render into the shared API Secret; the chart refuses to
render without them, so a deploy with either variable unset fails before anything
changes.
Local runs read them from `.env`, and the API test suite sets its own in
`api/tests/conftest.py`.

No Agent restart is required: a change takes effect as soon as it is saved.
`budget_usd` is a non-negative finite number and is required on the ceiling — it can
be changed but not cleared, so "no practical limit" is a very large amount.
`budget_duration` is one of `1d`, `7d` or `30d`, defaulting to `30d`; LiteLLM renews
these on calendar boundaries (next midnight, next Monday, the 1st of the month), which
is what keeps the Organization and its Agents renewing together. Changing only an
amount preserves spend and the renewal date; changing the window moves the next
renewal without resetting spend.

**Rollout (AF-337): no manual step is needed.** LiteLLM keeps one running spend total
per key and per team and only zeroes it when a window renews, so a key or team that
was never capped carries everything it has ever spent into its first window. Three
things keep that from refusing anyone at rollout:

- The migration gives every existing Organization without a ceiling $10,000 a month
  rather than `ORGANIZATION_DEFAULT_LLM_BUDGET_USD`: high enough that its team's
  lifetime spend refuses nobody, while the team gets a window and renews on the 1st.
- It sets every existing Organization's default Agent limit to its ceiling (that
  $10,000, or the ceiling it already had from AF-303), so existing Agents are not held
  to `AGENT_DEFAULT_LLM_BUDGET_USD`; the team stays the only limit that binds.
- The first time a limit is written to a key that has never had a window (every key
  created before AF-337), the API zeroes that key's spend first
  (`POST /key/{key}/reset_spend`), so its cap measures from then. This happens on the
  reconciler's first pass after the deploy. Spend logs, and so cost records, are
  untouched.

From the first renewal on, team spend is per window, and a platform administrator can
set a real limit without any reset. One edge case remains: LiteLLM cannot zero a
single team, so an Organization without a ceiling whose team has already spent more
than $10,000 in total, or one given a real limit before its first renewal, is measured
against lifetime spend until the 1st. LiteLLM's only team-wide option is
`POST /global/spend/reset`, which zeroes every key and team at once.

Saving a limit writes the row first and then pushes it to LiteLLM. A
proxy failure returns `502` with the amount already stored, because losing an
administrator's setting because the proxy blinked is worse than a delayed push. The
`llm-budget-reconciliation` job pushes stored limits onto every team and
Agent key every 15 minutes to repair exactly that kind of drift, logging
`Organization LiteLLM budgets reconciled`. It then sets every live Agent key's model
list ([LLM Providers](../features/llm-providers.md#provider-access)), logging
`Agent key models reconciled (<keys> keys, <changed> updated)`, or how many failed with
each failure logged by Agent id. So a changed default, decision model or Playbook
model reaches the keys of Agents not started since within one interval. Last, it
stops each running Agent and Bot its Organization can no longer run, which a provider
save skipped while it was busy, and never starts one
([LLM Providers](../features/llm-providers.md#provider-access)). Like the
other periodic jobs it runs on the [job engine](#job-engine), one pass at a time whatever
the API replica count, and the API itself never contacts the proxy at startup. A
budget saved while the proxy was unreachable is therefore applied within one interval
rather than at the next restart.
Run either pass by hand with `make reconcile-llm-budgets` or `make run-llm-budget-alerts`.

`ORGANIZATION_LLM_BUDGET_ALERT_THRESHOLDS` sets the percentages at which an
Organization's Owners and Admins are notified — comma separated, each between 1 and
100, defaulting to `80,100`. A malformed list refuses to boot rather than quietly
alerting nobody. The value is read by the API and by the
`llm-budget-alerts` job, which runs every 5 minutes over every
Organization and every Agent key. The same thresholds apply to an Agent's own limit,
whose alerts go to its creator and Owners. Alerting is informational: the limit is
enforced in the request path, so the interval only bounds how late someone is told.

Agents created before an Organization had a team carry none on their key, so the
Organization's limit does not bind them until they are enrolled. A Platform
Administrator does that from the Organization's page, where uncovered Agents are
named beside the limit controls and the button reports anything it could not enroll.
Historical pre-enrollment spend stays in reports but is not added to the new team
counter.

## Transactional email

Invites, password resets, and agent lifecycle notifications send through
[Cloudflare Email Service](https://developers.cloudflare.com/email-service/api/send-emails/rest-api/)
(`POST https://api.cloudflare.com/client/v4/accounts/{account_id}/email/sending/send`,
Bearer token). `../../api/infrastructure/email/client.py` is the only place that
talks to the provider; `EmailService` above it is transport-agnostic.

- **`CLOUDFLARE_ACCOUNT_ID`** and **`CLOUDFLARE_API_TOKEN`** are GitHub secrets; **`SENDER_EMAIL`** is a GitHub variable. All three flow through `helmfile.yaml.gotmpl` into the API chart's Secret. Unset leaves delivery disabled: sends are logged and no-op rather than raising.
- The API token MUST carry the **Email Sending: Edit** permission on the account in `CLOUDFLARE_ACCOUNT_ID`.
- `SENDER_EMAIL`'s domain MUST be onboarded for Email Sending in that account,
  or Cloudflare rejects sends from it. Add domains under **Compute → Email
  Service → Email Sending** in the Cloudflare dashboard; DNS propagation can
  take up to 24 hours.
- **Each environment sends from its own `mail.`-style subdomain**, never the root domain — production `noreply@mail.agentbarn.dev`, staging `noreply@mail-staging.agentbarn.dev`. Sending reputation is scored per-domain, so this keeps a damaged reputation away from the root domain that serves the website and logins, and away from other environments.
- **`SENDER_EMAIL` is the only per-environment value.** `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` are shared references reused across both environments, because one `Email Sending: Edit` token covers every verified domain on the account. Consequence: rotating that token takes both environments down at once. A token cannot be scoped to a single sending domain, so per-environment tokens would buy revocation independence but not access isolation.
- **[Sending quotas](https://developers.cloudflare.com/email-service/platform/limits/)
  are account-scoped and can change with account standing and
  sending behavior.** Staging and production share that quota, so check the
  account's current limit before a staging load test or send loop that could
  starve real invites.
- Message size is capped at 5 MiB including attachments. The inline barn logo is sent as a base64 attachment with `disposition: "inline"` and a snake_case `content_id` matching the `cid:` reference in the MJML templates — `contentId` is the Workers binding's spelling and is not accepted by the REST API.

## Product analytics

Business events go to the Agent Barn PostHog project (EU) through the `product_analytics.posthog` Event Handler. What is sent is defined in [`../features/product-analytics.md`](../features/product-analytics.md).

- **`ANALYTICS_ENABLED`** flows through `helmfile.yaml.gotmpl` into the API chart's Secret. Every API process reads that Secret, the worker included.
  - The chart, the Helmfile and `Config` default to on. Set `ANALYTICS_ENABLED=false` to opt out. A blank value counts as off in `Config`; Helmfile treats a blank as unset and uses its on default. The local development `.env.spec` ships true, so local stacks report as `installation_environment=local`; tests explicitly set false.
- **Where it is on, and where it is off:**
  - `deploy.yml` sets it to `true` on both `main` and `staging`. Staging events are labelled with the staging `WEB_APP_URL` host as `installation_name` (`installation_environment=remote`); exclude that name to see production only.
  - `deploy-public.yml` sets it to `true`.
  - `.env.deploy.spec` ships `true`, as do customer release bundles.
  - Plain Helm and Helmfile installs also report by default.
- **User privacy.** Analytics never sends user email or full name. The former user-details setting has been removed; stale environment entries have no effect in updated processes. Previously sent personal details require separate PostHog cleanup.
- **Installation label.** Events use the `WEB_APP_URL` hostname for remote installs, or `local-<first 8 UUID characters>` for localhost, loopback, unspecified IPs, or a missing host. The `installation_environment` property labels these as `remote` or `local`; it does not control telemetry. A developer stack with a custom domain is labelled remote. There is no name override, and URL changes preserve the Installation UUID. See [`../features/product-analytics.md`](../features/product-analytics.md).
- **`ANALYTICS_POSTHOG_HOST`** and **`ANALYTICS_POSTHOG_PROJECT_TOKEN`** default to the EU host and the Agent Barn project token committed in `api/core/config.py`. Override them only to point an install at a test receiver. The project token is write-only and public by design; never commit a personal API key (`phx_`).
- **Message counts job.**
  - `analytics-message-counts` runs at minute 15 each hour (`api/jobs_app.py`). It sends the previous closed hour's counts, then that hour's first runs and activations.
  - The jobs worker runs it only when `analyticsEnabled` is `"true"`.
  - Run the same pass by hand with `make report-message-counts`.
  - It reads `ANALYTICS_*` from the API Secret only. A `kubectl set env` on the Deployments does not reach it, so set it on the `<release>-jobs` Deployment when pointing a test stack at a recording endpoint.
- **Outbox volume.** Every successful login writes one Outbox Message and one Event Delivery, and outbox rows are never pruned. Expect `user.logged_in` to dominate the Platform Event Delivery Monitor.
- **Testing.** Local and staging stacks report to the real project deliberately; filter `installation_environment = remote` and exclude the staging `installation_name` to see production only. Events cannot be removed from the project, so for end-to-end checks of analytics itself set `ANALYTICS_POSTHOG_HOST` to a local recording endpoint.

## Per-Agent email addresses

Agents reachable by email get their own address on a dedicated subdomain, receive mail through a Cloudflare Email Worker, and reply through the same Email Sending path as transactional mail. Rationale for the Worker: [`../adr/2026-08-31-cloudflare-worker-for-inbound-email.md`](../adr/2026-08-31-cloudflare-worker-for-inbound-email.md).

- **`AGENT_EMAIL_DOMAIN`** (GitHub variable, `STAGING_` variant) and **`EMAIL_INBOUND_SECRET`** (GitHub secret, `STAGING_` variant) flow through `helmfile.yaml.gotmpl` into the API chart's Secret. Unset leaves the Email platform refusing new Communication Connections; nothing else changes, so an environment whose Cloudflare domain is not yet onboarded can safely leave them blank. Both are read by the **Communications deployment** as well as the API — it mounts the same Secret with `envFrom`, so no separate wiring exists.
- Unlike the shared `CLOUDFLARE_API_TOKEN`, `EMAIL_INBOUND_SECRET` is **per-environment**, and the two environments' values **must differ**: it is the only credential guarding mail injection, so a staging leak must not be usable against production. Generate with `openssl rand -hex 32`.
- **The subdomain must be onboarded twice** — once under **Compute → Email Service → Email Routing** (inbound MX) and once under **Compute → Email Service → Email Sending** (the `From` address). They are separate flows with separate DKIM selectors (`cf2024-1._domainkey` and `cf-bounce._domainkey`). Sending verification can take up to 24 hours, and until it is Verified inbound works while every agent reply fails with a `550`-class error — a split that reads like a reply bug rather than a provisioning gap.
- A subdomain is added from **inside the apex domain's settings** (Email Routing → select the apex → Settings → Subdomains), not as a new domain of its own. There is no top-level "onboard a subdomain" action.
- **Subaddressing must be switched on explicitly** at **Email Routing → Settings**. It is **off by default**, and until it is enabled `agent+<slug>-<token>@…` matches no rule at all: the sender gets `550 5.1.1 Address does not exist` and **nothing is written to the Email Routing activity log**, because no rule ever matched. A bounce with an empty activity log is the signature of this being off.
- **One routing rule serves every agent.** With subaddressing enabled, a single custom-address rule for `agent@agents.agentbarn.dev` → Worker matches `agent+<slug>-<token>@agents.agentbarn.dev` and preserves the `+tag` in `message.to`. The local part must equal `AGENT_EMAIL_MAILBOX` (default `agent`). No Cloudflare API call happens when an Agent is created. Catch-all is zone-apex only and cannot be used on a subdomain; making the subdomain its own zone is Enterprise-only.
- The Worker must exist before the rule can point at it, so deploy it first — the destination picker only lists deployed Workers.
- **One domain, Worker and variable set per cluster.** A domain carries a single Email Routing rule, so two clusters cannot share one: whichever Worker the rule names receives every message, and the other cluster's addresses resolve against a database that has never heard of them — answered `202` with an empty acceptance, which Email Routing reports as "handled".

  | Domain | Cluster | Wrangler env | Worker | Variable / secret |
  |---|---|---|---|---|
  | `agents-staging.agentbarn.dev` | staging (k3s) | `staging` | `agentbarn-email-inbound-staging` | `STAGING_AGENT_EMAIL_DOMAIN` / `STAGING_EMAIL_INBOUND_SECRET` |
  | `agents-prod.agentbarn.dev` | prod (k3s) | `prod` | `agentbarn-email-inbound-prod` | `AGENT_EMAIL_DOMAIN` / `EMAIL_INBOUND_SECRET` |
  | `agents.agentbarn.dev` | cloud (Talos) | `cloud` | `agentbarn-email-inbound` | `PUBLIC_AGENT_EMAIL_DOMAIN` / `PUBLIC_EMAIL_INBOUND_SECRET` |

  All three pairs must differ. The Worker environment names its **cluster**, never a role: while `production` meant the k3s cluster in `deploy.yml` and the Talos cluster in `wrangler.toml`, a Worker was published aimed at one and handed the other's secret, and every production message was rejected `401`.
- **The Worker deploys through CI**, not by hand, and **each environment's Worker is published by the workflow that deploys the cluster it posts into**. `deploy.yml`'s `deploy-worker` publishes `staging` and `prod` when `workers/**` changed; `deploy-public.yml`'s publishes `cloud` on a release tag, gated on `PUBLIC_AGENT_EMAIL_DOMAIN` being set so an environment without agent email is unaffected. Both run only after their cluster deploy succeeds — the Worker posts into the product API, so the cluster must already hold the matching secret. Pull requests run `wrangler deploy --dry-run` for all three through `ci.yml`, which needs no Cloudflare credentials. This requires **`CLOUDFLARE_WORKERS_TOKEN`** (account-owned, scoped to `Workers Scripts: Edit`), deliberately separate from the `Email Sending: Edit` token so one leak cannot both send mail as the domain and replace the Worker receiving it.
- **Both the cluster deploy and the Worker publish fail when an environment's domain is configured but its secret is empty**: the API rejects a blank configured secret outright, so an unset value bounces every inbound message with `401` rather than degrading. Each guard selects its secret with a shell `case` over separately passed values, never `A && B || C`, which yields `C` whenever `B` is empty and would validate the wrong environment's secret. `worker.yml`'s guard exports the resolved value to `$GITHUB_ENV` and the publish step consumes that, so the value checked is provably the value uploaded — a second expression could not express three environments and would reintroduce the drift.
- **The Worker is built from the commit being deployed.** `deploy-public.yml` passes the resolved release sha to `worker.yml`, so a `workflow_dispatch` of an older tag republishes that tag's Worker rather than whatever the dispatch ref points at.
- **`EMAIL_INBOUND_SECRET` is written to the Worker and the cluster by the same run**, from one GitHub secret, so the two cannot drift. **Rotating it has a brief window**: the two are updated by consecutive steps, so mail arriving between them bounces `401`. To rotate without that, set the Worker's copy first with `wrangler secret put EMAIL_INBOUND_SECRET --env <env>`, then update the GitHub secret and deploy.
- **Break-glass manual deploy** (a broken pipeline, or first-time bring-up before the token exists): `cd workers/email-inbound && bun install --frozen-lockfile && bunx wrangler deploy --env <staging|prod|cloud>`. Prefer CI — a hand-deployed Worker can drift from the committed source with nothing detecting it.
- **A routing rule names one specific Worker, and CI cannot repoint it.** When an environment's rule was created against a differently-named Worker — a `--env local` one used for tunnel testing, say — publishing through CI creates the correctly-named Worker but leaves the rule pointing at the old one, so mail keeps going to the stale Worker. Cut over in this order: **let CI publish first, then repoint the rule's destination, and only then delete the old Worker.** Deleting first leaves the rule aimed at nothing and bounces every message for that domain.
- **Delete `--env local` Workers when finished.** They point at a `cloudflared` tunnel that stops existing when the laptop closes, and an account accumulating them is an account where it is easy to point a rule at the wrong one.
- Deploys publish a **new version of one Worker per environment**, not new Workers; Cloudflare retains ~100 versions for `wrangler rollback`. That is why the deploy is path-filtered: unrelated merges would otherwise consume the rollback history.
- **Local k3d testing**: a Worker runs on Cloudflare's edge and cannot reach a local cluster. Either expose the product API with a tunnel (`cloudflared tunnel`) and point `INBOUND_URL` at it, or skip the Cloudflare hop entirely and exercise the whole Agent Barn path by posting the Worker's JSON straight at `/communications/v1/webhooks/email/inbound` with the configured bearer token.
- **Agent mail draws on the same account-wide sending quota** as invites, password resets, and lifecycle notifications, across both environments. A chatty Agent can starve real user invites; see the quota note above.
- Relevant limits: 200 routing rules per domain, 200 verified destination addresses per account, 30 domains per zone, 25 MiB inbound message size.

## Optional integration isolation rollout

The [integration contract](../features/integrations.md#optional-credential-isolation) owns mode defaults, source binding and recovery. Prepare new immutable base-image versions for both runtimes when releasing this change; rebuild and run their smoke/runtime suites before enabling isolated SharePoint. Publish no replacement under an existing `VERSION` tag. Deploy the expanded schema and matching API, gateway and UI together. Both API and gateway need the same encryption key and operator Firecrawl configuration. Application rollout preserves existing Agent pods/modes; explicitly restart selected Agents to apply the new generation and verify their Keys metadata.

Isolated Apollo requires both runtime images to be rebuilt with `aai-apollo-routing.patch`. Publish new immutable image versions before rollout; an older image can send `apollo health` outside the gateway. Migration `0d612dc60e9a` preserves direct routing for pre-existing Apollo credentials and leaves existing policy choices unchanged.

Custom API connections require both runtime images to include the pinned aai-cli
revision from `main` with `custom-api request` (aai-cli PR #30). Hermes 0.2.10
and OpenClaw 0.7.7 pin merged commit `69d280f0762200fde5bea164adee83573eef5ea1`. Rebuild and verify both images before enabling
these connections; older images do not include the command. During release
preparation, assign new immutable runtime versions under the versioning rules below
and deploy the connection migration, API, credential gateway and UI together.
Existing Agents apply connection changes only on an explicit start or restart.

GitLab requires both runtime images to include the `gitlab` command (aai-cli PR #35).
Hermes 0.2.11 and OpenClaw 0.7.8 pin merged commit
`826339ad92c874ca8fe93035ae75be8631e5a4ba`, which also carries the Custom API command.
Rebuild and verify both images, and publish them, before deploying the GitLab
migration, API, credential gateway and UI; an older image has the GitLab form and
skill but cannot run either. The template seeder does not update templates that
already exist, so on an existing environment the PR Reviewer template keeps requiring
GitHub or Bitbucket until a new version of it is published.

[Browser](../features/agent-browser.md) for Hermes Agents requires Hermes 0.2.16, which adds agent-browser and
hides the image's Chrome by default. Publish it before deploying the API; on an older image
an Agent would look for a Chrome link that is not there. Restart Hermes Agents afterwards to
drop the Firecrawl browser tool that never worked; until then they keep it.

For a failed application, open the integration setup and Apply & Restart to retry, or select Restore previous mode and then Apply & Restart. A SharePoint reconnect-required message means the broker could not prove continuity; reconnect the sign-in before retrying. Preserve the aai-cli PVC store/key/marker until the handoff succeeds. Credential setup failures now stop startup; repair a corrupted store/key pair rather than booting with stale credentials. The gateway cache needs no separate service or replica affinity. Apply & Restart returns after provisioning; a slow image pull remains unverified and is not torn down on a readiness timeout. If an old pod stays Terminating past the termination budget, inspect its node and volume state before retrying; an operator must establish that the old process cannot run before forcing deletion. Preserve its gateway authorization until termination is established.

Before rolling the application/schema back, apply direct SharePoint through the current API to hand back the latest service-side grant, then stop affected Agents. Do not downgrade while isolated SharePoint generations are live. The generation migration's downgrade requires `AGENT_TOKEN_ENCRYPTION_KEY` when SharePoint rows exist; it removes broker/cache metadata from encrypted payloads while preserving the latest refresh token so older strict schemas can decrypt them. It keeps the latest service-side refresh grant. Downgrade removes the revision marker metadata, so the older setup imports that DB grant again; it cannot capture any subsequent direct-PVC rotation. Keep the rollback interval short and reconnect if Microsoft refuses that grant. Default-source policy is discarded on schema downgrade because older applications have no such binding; restart Agents under the older application's routing after rollback. Keep a database backup and the PVC together; a mode change cannot revoke credentials already received by an Agent.

## Native runtime gateway rollout

- Transport ownership is fixed by Platform under the [runtime ownership contract](../architecture/runtime-and-deployment.md#platform-plugin-boundary). Current Config, chart values/Helmfile, deployment workflows, and deployment spec no longer expose or forward `COMMUNICATIONS_NATIVE_PLATFORMS`/`communicationsNativePlatforms`. Stale environment values are ignored and cannot restore chat gateway transport. Retire externally managed GitHub variables and deployment overrides as an operator task after older releases no longer depend on them.
- Before replacing flag-controlled application replicas, verify their existing allowlist is `slack,discord,telegram,teams`, excluding chat gateway sessions and claims. This chart retains that hard-coded Secret key to fence older replicas restarting during its pre-upgrade hook. Roll every application replica and background worker onto fixed ownership before removing the key in a follow-up release; an older replica restarting against a Secret without the key could otherwise restore its empty-default gateway fallback. Restart affected Agents onto compatible Hermes/OpenClaw images to rebuild native configuration; application rollout alone does not restart Agent pods.
- Before deploying the chart or running its pre-upgrade migration hook, inspect the **running processes** in every API, Communications, and worker replica of the older release. Updating a repository variable or Secret does not change an existing process environment. Use the target namespace and release below; this prints only the transport allowlist:

  ```bash
  rollout_namespace='<namespace>'
  rollout_release='<api-helm-release>'
  for component in api communications worker; do
    for pod in $(kubectl -n "$rollout_namespace" get pods \
      -l "app.kubernetes.io/name=agentbarn-api,app.kubernetes.io/instance=$rollout_release,app.kubernetes.io/component=$component" \
      -o name); do
      echo "$component $pod"
      kubectl -n "$rollout_namespace" exec "$pod" -c "$component" -- \
        python -c 'import pathlib; entries=pathlib.Path("/proc/1/environ").read_bytes().split(b"\0"); print(next((v.decode() for v in entries if v.startswith(b"COMMUNICATIONS_NATIVE_PLATFORMS=")), "COMMUNICATIONS_NATIVE_PLATFORMS=<missing>"))'
    done
  done
  ```

  Confirm every expected replica was inspected and every flag-controlled process includes all four `slack,discord,telegram,teams` platforms. An empty result is not success. If PID 1 is a launcher, inspect the actual application process environment instead. A missing/incomplete value blocks retirement migration: first roll the older chart/application with the complete allowlist, verify live processes and cessation of native gateway sessions/claims, then deploy this release. Keep the Secret fence until all application and worker consumers run fixed ownership.
- Rollback requires a compatible application/runtime release. Never re-enable legacy provider sessions or replay historical chat Deliveries. Web Chat and Email still require the Communications deployment.
- Before applying native-work retirement revision `72c4a9e1b6d8`, fence older applications from native sessions/claims using the allowlist above and stop their in-flight provider sessions. The chart migration hook runs before application rollout. This data-only revision cancels pending/processing native work atomically with content-free journal entries; it does not drop columns, change credentials/history, or touch Web/Email work. Its downgrade changes only the Alembic revision marker and never undoes cancellations or removes journal history. Physical driver/ingress-lease column removal must wait until all mapped readers/writers of those columns have exited.
- Deploy a Hermes image built without the retired completion-capture patch together with the new runtime assembly, then restart affected Agents. Old pods keep their mounted bridge until restarted; restored volumes run the same sanitation at start. The retained history patch must remain in the Hermes image.
- Restart affected OpenClaw Agents after deploying the native message-tool correction so their ConfigMap and saved configuration receive the [startup sanitation](../architecture/runtime-and-deployment.md#runtime-neutral-communications). This correction is delivered by the API's builder and startup script; it requires no new base image.
- Driver-default revision `8b1d5e7f9a23` adds an empty-string database default to the existing non-null `driver_key_encrypted` column without rewriting existing rows. Apply it before deploying current code, which omits driver and ingress-lease columns from its mapping and writes. Its downgrade removes only the database default and preserves values; deploy writers that explicitly supply the driver column before downgrading. Retained legacy driver/ingress-lease values are inert and untouched by current code, including Connection retirement and Agent deletion; provider credentials and credential identities are still scrubbed. Older mapped readers/writers can coexist while fenced as above; do not drop driver or ingress-lease columns until all their deployed consumers have exited.
- The legacy runtime `/communications/v1/agents/{agent_id}/messages` path is an authenticated `410` handler only. Remove that handler after confirming every deployed Agent pod has restarted onto bridge-free configuration (including the matching Hermes image), restored volumes run startup sanitation, and legacy submissions have ceased. Code cleanup alone does not establish that cutoff; do not restore the initiated-send service during rollout or rollback.
- Review `[messaging-retirement]` startup counts and the Agent-volume `retired-messaging-audit.json` report (`/opt/data` on Hermes, `/home/node/.openclaw` on OpenClaw). `job_audit=unreadable` requires inspecting the native store before treating the audit as complete. `report_write=failed` means the report could not be saved (without masking `job_audit=unreadable`); startup continues after plugin removal, but repair volume permissions and inspect the native store before declaring the audit complete. Reports contain job IDs and flags, not prompts, message content, or destinations.
- Repair listed jobs through the native scheduler only after verifying their stored Connection, allowed recipient, and thread policy. Hermes `api_server`/`connection:` origins and OpenClaw `last` destinations do not prove a usable native recipient. Missing explicit recipients are accepted only with a usable configured native home (`defaultTo` in the merged OpenClaw config or the Hermes home-channel environment); the no-home sentinel is never accepted. Disabled jobs, completed/paused Hermes jobs, Hermes "No channel post" Agent Webhook one-shots (`agentbarn-hook-*` with `deliver: local`), and OpenClaw main-session jobs without delivery are excluded. Malformed jobs mark the audit unreadable while other jobs remain auditable. Required managed-plugin removal must succeed before runtime startup. Preserve schedules, job identity, and session history; never replay the retired spool or infer delivery from it. No automatic rerouting is performed. Startup jobs should explicitly select a configured native home platform. Web Chat and Email support ordinary replies, not scheduled pushes.

## Agent Barn Telegram

Agent Barn's own Telegram bot lets Organizations use Telegram without bringing a bot. See `../features/communications/CHANGELOG.md` for how linking, relaying, and the Bot API proxy work.

- **`AGENTBARN_TELEGRAM_BOT_TOKEN`** is a GitHub secret and **`AGENTBARN_TELEGRAM_BOT_USERNAME`** (the bot's username, without `@`) a GitHub variable, with `STAGING_` variants for staging and `PUBLIC_` variants for the public cluster. Both flow through `helmfile.yaml.gotmpl` into the API chart's shared Secret. Unset hides the Agent Barn Telegram Platform in that environment; existing Connections stay readable.
- **Create one bot per environment** with @BotFather (`/newbot`). Telegram lets only one process poll a bot, and the Communications process takes over every update the bot receives, so a bot must never be shared between environments, developers' local stacks, or anything else.
- The token never leaves the Communications process: Agents get a per-Connection stand-in token for Agent Barn's proxy. Rotating the token (BotFather `/revoke`) needs only a redeploy, not Agent restarts.
- Optional tunables, normally left unset: `AGENTBARN_TELEGRAM_RUNTIME_WEBHOOK_URL` (where linked users' messages are delivered to an Agent; defaults to its in-cluster Service on port 8443) and `AGENTBARN_TELEGRAM_BOT_RATE_PER_SECOND` / `AGENTBARN_TELEGRAM_ORGANIZATION_RATE_PER_SECOND` (defaults 25 and 5).
- Polling and proxying run on one Communications replica at a time (a database lease decides which). Rate limits are per process, which holds while `communications.replicaCount` is 1.

## Payments (Stripe)

Organizations on Credit buy more through Stripe Checkout (see `../features/credit.md`), and Owners subscribe to paid Tiers through it ([Tiers](../features/tiers.md#subscriptions)). Off until a Platform Administrator turns payments on.

- **Turning payments on** is a platform setting: **Take payments** under Billing on the platform settings page, off by default, and refused until the deployment has both Stripe secrets below. Off stops new purchases (checkout answers 404, and the Billing page offers no Buy credit); balances and history stay readable. The webhook is served whenever `STRIPE_WEBHOOK_SECRET` is set, so payments already made, refunds and disputes still land after payments are turned off. A webhook secret requires the secret key whether payments are on or off (the webhook reads refunds from Stripe): the API refuses to boot otherwise.
- **`STRIPE_SECRET_KEY`** and **`STRIPE_WEBHOOK_SECRET`** are GitHub secrets with the same prefixes, flowing through `helmfile.yaml.gotmpl` into the API chart's shared Secret. Give each environment its own: staging a Stripe sandbox, production the live account. The secret key may be a restricted key with write access to Customers, Checkout Sessions, Subscriptions, Subscription Schedules and the customer portal, and read access to Refunds, PaymentIntents, Prices, Products and Invoices (the webhook reads a refund's current status, whether a payment is a credit purchase, and a subscription's current state, because Stripe doesn't deliver events in order).
- **Webhook endpoint:** in the Stripe Dashboard, point an endpoint at `https://<API host>/api/v1/billing/stripe/webhook` for `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `refund.created`, `refund.updated`, `refund.failed`, `charge.dispute.funds_withdrawn`, `charge.dispute.funds_reinstated`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.paid` and `invoice.payment_failed`, and store its signing secret as `STRIPE_WEBHOOK_SECRET`. Locally, `stripe listen --print-secret` prints a `whsec_` to use instead, and `stripe listen --events checkout.session.completed,checkout.session.async_payment_succeeded,refund.created,refund.updated,refund.failed,charge.dispute.funds_withdrawn,charge.dispute.funds_reinstated,customer.subscription.created,customer.subscription.updated,customer.subscription.deleted,invoice.paid,invoice.payment_failed --forward-to localhost:<API port>/api/v1/billing/stripe/webhook` relays them (recent Stripe CLIs refuse to listen without `--events`).
- **Setting an account up for Tier subscriptions:** `make stripe-setup-tiers` (add `ARGS=--dry-run` to see what it would change) creates, from the Tier catalog, a Product and a monthly Price for each paid Tier with the Tier's key as its lookup key, and the customer portal's configuration (card, billing details and invoices; cancelling at the period's end; no plan switching). With `ARGS=--webhook-url=https://<API host>/api/v1/billing/stripe/webhook` it also adds any missing events to that endpoint. Run it with a key that can write Products, Prices, the customer portal and webhook endpoints: the sandbox first, then the live account. It changes only what differs, so it is safe to run again, and after changing a paid Tier's price it moves the lookup key to a new Price. Two settings aren't available through the API: in the Dashboard's billing settings, retry failed subscription payments for the payment grace period (7 days by default), then cancel the subscription.
- **Testing subscriptions in the sandbox:** pay with `4242 4242 4242 4242`; `4000 0000 0000 0341` subscribes but fails every renewal. Renewals need a Customer on a Stripe test clock, advanced past the period's end.
- Minimum and maximum purchase and the purchase fee are platform settings, edited on the platform settings page. $1 of credit is always $1 of model spend; the purchase fee (0% by default, so the platform absorbs Stripe's fee) is the only markup. The minimum can't go below $0.50, Stripe's smallest card payment.
- A payment for an Organization that has left credit meanwhile grants nothing: it is recorded on the platform audit log as `platform.credit_purchase.unapplied` (and logged as an error) for someone to refund in Stripe.

## Anomaly checks

The `anomaly-checks` job (`anomalyChecks` chart values, `11-59/15 * * * *`) compares
each Agent of an Organization where [anomaly detection](../features/anomaly-detection.md#when-detection-runs)
runs with its own last 14 days. It checks nothing until a Platform Administrator turns it on
in Platform settings → Unusual activity, which a new environment and an upgrade to this
release both start without; each run also stops detection for Organizations no longer eligible. It runs five minutes after each cost sync starts, so the LLM
figures it reads are as fresh as they get; it reads them only up to the last completed sync.
It needs only the API's Secret (the database), no cluster access. An Agent whose check
fails is logged and the rest are still checked; the Job succeeds and the next run retries
that Agent. Only a run that cannot check at all (no database) fails the Job. Locally the
[jobs worker](#job-engine) runs it too; `make run-anomaly-checks` runs one pass from the
host.

## Activity review

The `activity-review` job (`activityReview.enabled` chart value, `1-59/15 * * * *`) has
the decision model review the new tool calls and messages of each opted-in Agent that
has any, every 15 minutes
([Activity review](../features/anomaly-detection.md#activity-review)). It runs in the
[jobs worker](#job-engine) like every periodic job, one pass at a time. A pass stops
going back to busy Agents after eight minutes, is killed at 14 if it hangs, and is not
retried; the next pass carries on from what was recorded. It uses the database and
LiteLLM only. Its log lines (`Reviewed N agents in M organizations`, counting only Agents with activity) are in
the worker's log, and its runs in the engine's dashboard. An Agent whose review fails is
logged and retried next pass; after an hour of failures the review moves past that
Agent's backlog with a warning. Locally the [jobs worker](#job-engine) runs it too;
`make run-activity-review` runs one pass from the host.

## Connection pooling (PgBouncer)

The application reaches its PostgreSQL server through PgBouncer in transaction mode.
[Connection pooling](../architecture/connection-pooling.md) owns what connects where, the
sizes and what code may not do behind it;
[the ADR](../adr/2026-12-15-pgbouncer-pools-application-connections.md) owns why.

- **Clusters:** the `pgbouncer-app` release (`helm/pgbouncer`) syncs after `postgres-app`
  and before `agentbarn-api`, with the database user and password `postgres-app` already
  takes. It needs no new GitHub secret or variable. The first deploy that includes it
  moves every API workload onto the pooler in that rollout; the migration hook keeps a
  direct connection.
- **Local:** `./run.sh` starts the `pgbouncer` Compose service with the stack. It listens
  on `127.0.0.1:${PGBOUNCER_PORT:-6432}` for host-run tools; `.env`'s `DB_CONNECTION_URL`
  stays direct unless you point it there.
- **Looking inside:** connect to the `pgbouncer` database as the application's role and
  run `SHOW POOLS;`, `SHOW CLIENTS;`, `SHOW SERVERS;` or `SHOW STATS;`, for example
  `kubectl exec deploy/pgbouncer-app -- psql -h 127.0.0.1 -U <user> pgbouncer -c 'SHOW POOLS'`
  (it asks for the password). `cl_waiting` above zero means clients are queuing for a
  server connection.
- **Changing a size:** edit the release's `databases` in `helmfile.yaml.gotmpl` (and
  `compose.yml`), keeping the total within PostgreSQL's `max_connections` as the
  architecture page describes. The pod restarts to apply it.
- **Restarts:** a rollout starts the new pod first, and the old one finishes the
  transactions it is serving before it exits. Clients reconnect on their own. If PgBouncer
  is down, every API workload fails its database calls until it is back; PostgreSQL itself
  is unaffected and still reachable directly at `postgres-app:5432`.
- **Bypassing it in an emergency:** set the `agentbarn-api` release's `dbConnectionUrl`
  back to `postgres-app:5432` and deploy. Each process then holds up to
  `DB_POOL_SIZE + DB_MAX_OVERFLOW` (40) PostgreSQL connections of its own, so lower
  `DB_MAX_OVERFLOW` in the same change.
- **Image updates:** bump the tag and digest in `helm/pgbouncer/values.yaml`,
  `compose.yml` and `api/tests/integration/test_connection_pooling.py` together.

## Job engine

Periodic jobs are moving onto a self-hosted Hatchet engine
([ADR](../adr/2026-12-15-hatchet-runs-platform-jobs.md),
[delivery state](../features/platform-jobs/CHANGELOG.md)). Locally too, the engine is the
only thing that runs them: `./run.sh` starts it and the jobs worker as its last step, and
there are no Compose loop services.

`make jobs-up` (`docker/hatchet/jobs-up.sh`) is that step on its own, and safe to repeat:
run it to restart the worker or to bring the engine back without the rest of `./run.sh`.
It creates a `hatchet` database on the app Postgres server, starts `hatchet-lite` (whose
queries go through [the pooler](#connection-pooling-pgbouncer), with its schema changes
and pub/sub listeners direct), mints a one-year worker token into `.env` as
`HATCHET_CLIENT_TOKEN` when none is set, and starts the `jobs` worker. It also removes
the containers of the retired loop services (`cost-sync`, `anomaly-checks` and the rest)
left by a stack started before they were removed, so no job runs twice. `./stop.sh`
stops the engine and the worker with everything else.

Without the engine, nothing runs the jobs locally. A job's `make run-…` target runs one
pass from the host.

- **Dashboard:** `http://localhost:8888` (`HATCHET_PORT`), bound to loopback. Sign in as
  `admin@example.com` with `HATCHET_ADMIN_PASSWORD` (default `Admin123!!`, read only when
  the engine first starts). Sign-up is off, so there is one tenant and the worker's token
  belongs to it.
- **Which jobs run:** all nineteen, as in a cluster. That includes `agent-autostop`,
  which stops local Agents nobody has used for the idle window. Set `JOBS_ENABLED` in
  `.env` to a comma-separated list to run fewer, then `make jobs-up`.
- **What a job needs:** whatever its pass reads. `volume-alerts` fails without the k3d
  cluster and `artifact-purge` without Garage, both of which `./run.sh` starts.
- **Adding a job:** one `Job(...)` line in `api/jobs_app.py` naming the module whose
  `main()` is one pass, with its schedule, time limit and retries, and one line for its
  switch in the API chart's `agentbarn-api.jobSwitches` helper. Job code never imports the
  engine's SDK. `api/tests/unit/test_jobs_app.py` fails when the registry and the chart's
  switches name different jobs, or when one minute would start more than four jobs.
- **How a run behaves:** each pass is a child process of the worker, so its output is in
  `docker compose --profile hatchet logs jobs` and the end of its stderr is on the failed
  run in the dashboard. A pass is killed at its time limit or when the run is cancelled,
  and a failed pass is retried as often as its `Job(...)` line says.
- **Starting over:** `docker compose --profile hatchet rm -sf hatchet-lite jobs`, drop the
  `hatchet` database, remove the `hatchet_lite_config` volume and clear
  `HATCHET_CLIENT_TOKEN`. The volume holds the keys that sign tokens, so a token minted
  before it was removed no longer works.

### In a cluster

Every deploy installs the engine (the `hatchet` release) and the `agentbarn-api-jobs`
worker. Every job runs on the engine; the chart has no CronJobs. It needs no secret and no
setting. A job whose own chart switch is off (`artifacts.purgeEnabled`, `memory.enabled`,
`analyticsEnabled` and the like) is left out of the worker's `JOBS_ENABLED` and does not
run.

- **Passwords:** the chart makes the `hatchet` role's password and the dashboard
  administrator's on the first install and keeps them in the `hatchet` Secret, which
  survives removing the release. Read the administrator's with `kubectl -n <namespace> get
  secret hatchet -o jsonpath='{.data.ADMIN_PASSWORD}' | base64 -d`. The engine reads it only
  when it first starts on an empty database, so editing the Secret does not change the
  account.
- **Database:** a `hatchet` database on `postgres-app`, owned by a `hatchet` role limited
  to 30 connections. The engine's queries go through `pgbouncer-app`, which gets a
  `hatchet` pool of 15 and checks the role's password against PostgreSQL itself; its
  schema changes and `LISTEN` sessions connect to `postgres-app` directly.
- **No way back to CronJobs:** the CronJob templates and the `JOBS_ON_ENGINE` setting
  were removed on 2026-12-16. If the engine or the worker is down, no periodic job runs
  until it is back; a single pass can still be run by hand with its `make` target or
  `python -c "from <module> import main; main()"` in an API pod.
- **Alerts when jobs stop:** the engine serves its own Prometheus metrics on the pod's
  `metrics` port (9090, `SERVER_PROMETHEUS_ENABLED`), which the monitoring chart scrapes
  as the `hatchet` job. Three critical alerts in its `agent-barn.jobs` group read them,
  each after five minutes: `JobEngineDown` (the engine cannot be scraped or has no
  target), `JobsWorkerDown` (the engine is up and no worker named `jobs` holds slots on
  it: the worker pod is down or its token is refused) and `NoJobSucceeding` (a worker is
  connected and no run has succeeded in 15 minutes: every pass failing or hanging). A
  deploy's restart of either pod stays under the five minutes. A fourth, `JobFailing`,
  is a warning per job: its last finished run failed with its retries spent and it has
  not succeeded in the ten minutes since. A job that runs every minute or five gets
  those ten minutes to recover; an hourly or daily one alerts ten minutes after one
  failed run. It resolves at the job's next success, or 26 hours after its last
  failure, which is how a job removed from the registry stops alerting. A run a retry
  rescued is not a failure, and a tick dropped because the last run was still going is
  not counted. The metrics need no sign-in, so the port is on
  neither the Service nor the Ingress; anything in the namespace network, Agent pods
  included, can read the run counts, the worker's name and the tenant ID.
  `make check-hatchet` holds the port, the scrape job and the worker's name together.
- **Dashboard:** sign in as `admin@agent-barn.com` with the password above.
  - **With a host** (`HATCHET_HOST`, optional per environment): open `https://<host>`.
    `deploy.yml` sets it in its `resolve-env` job, beside each environment's namespace:
    staging `hatchet.agent-farm-staging.k8s.aai-labs.com`, production
    `hatchet.agentbarn.k8s.aai-labs.com`. Changing either is a change to that file, not a
    GitHub variable. The public deploy (`deploy-public.yml`) takes it from the optional
    `PUBLIC_HATCHET_HOST` variable ([below](#public-github-variables)). The release adds an Ingress for the
    whole host, Traefik on `websecure` with a `letsencrypt-http01` certificate in the
    `hatchet-tls` Secret, the engine's URL and session cookie follow the host, and
    Platform → Environment health shows a **Job engine dashboard** button under
    Scheduled jobs (the API's `JOB_ENGINE_DASHBOARD_URL`, which Helmfile builds from the
    host). Under the cluster's wildcard record a `*.k8s.aai-labs.com` name needs no DNS
    change. It cannot be a path on an AgentBarn host, because the dashboard calls the
    engine's API at `/api` on its own host. Only the HTTP port is exposed; the worker
    stays on gRPC inside the namespace.
  - **Who can reach it:** anyone on the internet who has the host. The dashboard can
    trigger and cancel that environment's jobs, and only the administrator password
    guards it (sign-up, tenant creation and invites are off). The chart's
    `ingress.annotations` value is the place to add a restriction, such as a Traefik
    IP-allowlist or forward-auth middleware; nothing sets one yet.
  - **Without one** (the default): `kubectl -n <namespace> port-forward svc/hatchet
    8888:8888`, then `http://localhost:8888`.
  - **Setting, changing or clearing the host** changes the engine's URL, and the engine
    refuses tokens minted under another URL. The token hook finds the worker token
    refused and mints a new one, and the API release, which syncs after the engine,
    rolls the worker onto it: the host is also in the API Secret
    (`JOB_ENGINE_DASHBOARD_URL`), so the worker's `checksum/secret` changes with it, even
    on a re-run of the same commit. Jobs pause from the engine's restart until the
    worker's new pod is up.
- **Worker token:** the `hatchet-worker-token` hook Job keeps it in the
  `hatchet-jobs-token` Secret and mints a new one only when the engine no longer accepts
  it or it expires within 60 days. To force a new one, delete the Secret and deploy.
  Replaced tokens are not revoked; revoke one from the dashboard.
- **Do not change the administrator password secret** after the first install: the engine
  keeps the first one, and the token hook would fail to sign in. For the same reason an
  engine with a host refuses password changes from the dashboard
  (`SERVER_ALLOW_CHANGE_PASSWORD=false`).
- **The `hatchet-config` volume** holds the keys that sign tokens and survives
  `helm uninstall`. Deleting it invalidates every token; the next deploy mints another.

## Tier subscriptions and the Tier sweep

Paid Tiers are kept by subscriptions ([Tiers](../features/tiers.md#subscriptions)). Stripe
takes them wherever payments are on ([above](#payments-stripe)). Otherwise, for
demonstrations, `TIERS_MOCK_PAYMENTS=true` lets an Owner subscribe with a pretend payment that
charges nothing; it is a deployment setting (the `tiersMockPayments` API chart value), off by
default, and must stay off wherever customers pay. Locally, set it in `.env` and restart the
API. Subscriptions also need a paid Tier offered under **Tiers**.

The `tier-sweep` job (`tierSweep` chart values, every five minutes) finishes
subscription activations that stopped partway, ends demo subscription periods that have run out (Stripe renews its own), ends subscriptions past due
for longer than the payment grace period (cancelling them at Stripe), applies the Tier Holds
of Organizations whose choosing time is up, and stops any held Agent still running. It needs the API's Secret and, like cost sync, the
cluster access to stop and restart Agents and
the LiteLLM master key to push credit. Locally the [jobs worker](#job-engine) runs it
too; `make run-tier-sweep` runs one pass from the host.
A Platform Administrator can end a demo subscription's period immediately from the Platform
Organization page (**End period now**).

Each change to an Organization's subscription holds a transaction-level advisory lock on a
connection of its own for as long as it calls Stripe or stops Agents, so a transaction-pooling
proxy is fine; the transaction turns `idle_in_transaction_session_timeout` off for itself, and
a database-wide setting doesn't end it.

## Idle autostop

The `agent-autostop` job (`agentIdleAutostop` chart values, daily at 03:02 UTC) stops
running Agents nobody has used for their Organization's idle window
([Agents](../features/agents.md#idle-autostop)). Like the Tier sweep it needs the API's
Secret and the cluster access to stop Agents. `agentIdleAutostop.enabled: false` takes
the job out of the worker, which turns autostop off everywhere whatever Organizations chose.

The platform policy is set by Platform Administrators in Platform settings → Idle Agents.
While it is on, its days are the most any Organization gets. Until one saves it, it is two
optional settings in the shared API Secret, from the chart values
`agentIdleAutostop.defaultEnabled` and `agentIdleAutostop.defaultIdleDays`; once saved,
these no longer apply:

| Setting | Meaning |
| --- | --- |
| `AGENT_IDLE_AUTOSTOP_ENABLED` | Whether idle Agents are stopped. Empty or unset is `true`. |
| `AGENT_IDLE_AUTOSTOP_DAYS` | Days unused before an Agent is stopped, 1 to 90. Empty or unset is `7`. |

A run fails (exits non-zero) only when it stopped nothing and at least one Agent or Organization
failed, which points at the run itself: cluster access or the database. A failing `agent-autostop`
job means idle Agents are not being stopped anywhere; its logs name each failure. Single
failures are logged and retried by the next day's run without failing the run.

Locally the [jobs worker](#job-engine) runs it daily too, so a development Agent nobody
has used for the idle window (seven days unless Platform settings say otherwise) is
stopped like anywhere else. To keep yours running, list every other job in `JOBS_ENABLED`;
`make run-agent-autostop` runs one pass from the host.

## Leftover report

The `agent-leftover-report` job (`agentLeftoverReport` chart values, daily at 04:37 UTC) logs
one line counting the Kubernetes objects of Agents that no longer exist
([Agents](../features/agents.md#leftover-report)), and keeps the result in
`agent_leftover_report` for the environment health page. It only reads the cluster, through the API's
kubeconfig: list on Deployments, Services and PersistentVolumeClaims, as environment health
does, and get on ConfigMaps and Secrets. It never lists ConfigMaps or Secrets, and logs no
Secret's contents. It reads the ConfigMap and Secret of every deleted Bot on every run, two
reads of up to 10 seconds each, however old the deletion, so the run grows with the number of
deleted Bots. That number has not been measured; a run that reaches its 900-second limit is
stopped and fails, which shows as a failing job.
`agentLeftoverReport.enabled: false` takes it out of the worker.

`agentLeftoverReport.cleanupEnabled: true` (the jobs worker's `AGENT_LEFTOVER_CLEANUP_ENABLED`,
off by default) makes each run also remove the objects of up to ten Agents it judges
`leftover`, volumes included ([Agents](../features/agents.md#leftover-report)). A volume's data
cannot be brought back. Turn it on per environment only after reading that environment's report
for a few days: every id listed as `leftover` will be removed, ten a day. It needs delete on
Deployments, Services, PersistentVolumeClaims, Secrets and ConfigMaps, which the API already
uses to delete Agents. Each run logs `Leftover cleanup:` with the Agents cleaned, the objects
deleted, the Agents passed over and how many wait for the next day, and a line per object
deleted. Each cleaned Agent is audited as `platform.agent_leftovers.removed`. A refused delete,
such as one for an object made again under the same name, stops the run, which fails; find
why before the next day's run. Set it back to `false` to stop removing.

Find the line by `Leftover report (read only)` in the jobs worker's log. `leftover` counts
Agents whose deletion is proven by their row or an `agent.deleted` event; `no_proof` counts
Agents with objects but no row and no event, which need a person to look. A failed run is
not retried: it means the database or the cluster could not be read, and the next day's run
tries again.

## Staging environment

Staging is a fully separate stack in its own namespace (`agent-farm-staging`),
driven off the `staging` branch rather than a GitHub Environment. `main` remains
the k3s testing-ground deploy source. Hosted public production is the Talos
cluster via release tags; see [Public cluster (Talos)](#public-cluster-talos).
See
[`../adr/2026-07-13-staging-environment-namespace-isolation.md`](../adr/2026-07-13-staging-environment-namespace-isolation.md)
for why staging is a namespace.

- **Trigger:** `deploy.yml` runs on pushes to `staging` and `main`, and via `workflow_dispatch`; it resolves `NAMESPACE`/`ENVIRONMENT`/image-tag suffix/hosts/secrets from `github.ref_name`. Dispatching from anything other than `staging` or `main` fails the workflow.
- **Required check:** `ci.yml` ends in a `ci-gate` job (see [`testing.md`](testing.md#when-ci-runs)). The `Protect main and staging` ruleset SHOULD require it, so a pull request cannot merge on a red or cancelled component.
- **Checks:** `deploy.yml` skips lint and tests (`run_checks=false`) only when the pushed commit is the merge result of a pull request into the same branch whose head passed `ci-gate`, found through the commit's associated pull requests and that head's check runs. A direct push, a manual `workflow_dispatch`, a pull request without a passing `ci-gate` (including ones merged before the check existed), or any lookup failure runs the full checks, so an untested commit never ships. The single-Alembic-head check (`make check-migrations`) runs in either case, because two pull requests that each add a migration can pass CI separately and still leave two heads once merged in sequence. A failure in that preflight or in change detection stops the deploy before any image is pushed or released.
- **Images:** all four images (api, ui, hermes-base, openclaw-base) get a `-staging` tag suffix on staging; staging never pushes `:latest`, since each environment builds its own base images and their installed contents can diverge.
- **Change detection:** `deploy.yml` compares the current commit with the latest successful deploy run for the same branch. A failed deploy does not advance that baseline, so a later fix rebuilds every component changed since the last successful deploy. If no valid baseline can be found, or the workflow is dispatched manually, all four images are built.
- **Secrets/vars:** every per-env value uses a `STAGING_`-prefixed GitHub secret or variable, selected by a `github.ref_name == 'staging' && secrets.STAGING_X || secrets.X` ternary in `deploy.yml`. Shared references (registry, `OPENROUTER_API_KEY`, Google OAuth client, OneDrive sync Microsoft app, DB user/db names, and the Cloudflare email account/token) are reused as-is. Email follows the standard convention: only `STAGING_SENDER_EMAIL` differs, pointing staging at its own `mail-staging.` sending subdomain.
- **RBAC bootstrap:** the staging namespace and its deploy identities are
  provisioned out of band. Do not use `deploy.sh` as a staging entry point: it
  always applies `k8s/agent-farm-user.yaml` for `agent-farm`. The current
  `k8s/agent-farm-user.staging.yaml` defines `agent-farm-user`, while
  `deploy.yml` selects `agent-farm-staging-user` for the LiteLLM key job; align
  those names before treating that manifest as workflow bootstrap automation.
- **Isolation invariant:** the API pod's `K8S_NAMESPACE` env var (from `{{ .Release.Namespace }}` in the API chart) must stay wired, or the staging API would create agent workloads in the prod namespace instead of its own.

## Public cluster (Talos)

Hosted public Agent Barn runs on the dedicated Talos cluster, not on k3s. k3s (`staging` / `main` via `deploy.yml`) stays the AAI Labs testing ground. Public deploys only from a `vX.Y.Z` tag via `../../.github/workflows/deploy-public.yml`. Rationale: [`../adr/2026-08-27-public-cluster-release-tags.md`](../adr/2026-08-27-public-cluster-release-tags.md).

- **Trigger:** pushing a tag matching `v*.*.*`, or a `workflow_dispatch` with an
  existing tag. A manual dispatch uses the selected branch's Helmfile and
  configuration (normally `main`); API/UI use the requested release tag, while
  the checked-in image context and runtime `VERSION` values come from that tag's
  commit. Set `skip_build` to reuse images already in the registry.
- **Images:** API and UI use the git tag; Hermes and OpenClaw use their
  independent `VERSION` files. The workflow also publishes a moving `:latest`
  alias for each image, but Helmfile deploys the explicit release/runtime tags.
  Nothing in this workflow writes to `registry.k8s.aai-labs.com`.
- **Registry:** `PUBLIC_REGISTRY_URL` (`registry.agentbarn.dev`). Do not reuse the k3s registry password or R2 bucket.
- **Namespace:** still `agent-farm` so helmfile and `k8s/agent-farm-user.yaml` apply unchanged. This is a different cluster, so it does not collide with k3s.
- **Secrets/vars:** every public-only value is `PUBLIC_`-prefixed. Postgres **user/db names**, `AGENT_DEFAULT_MODEL` / `AGENT_MODEL_ALLOWLIST`, the Cloudflare email account/token, the Google OAuth client, and the OneDrive sync Microsoft app are reused. OpenRouter, Firecrawl, Slack webhook, DB passwords, and signing keys are **not** reused — copy a value into a `PUBLIC_` secret only when that sharing is intentional.
- **Kubeconfig:** `PUBLIC_KUBECONFIG_B64` must reach the Talos API (`https://<cp-1>:6443`). There is no bastion tunnel. `PUBLIC_POD_KUBECONFIG_B64` is what the API pod uses to manage agents; if unset, the workflow falls back to the deploy kubeconfig. Prefer a namespace-scoped kubeconfig for the pod, as on k3s.
- **Storage:** `PUBLIC_STORAGE_CLASS`. Intended value is `rook-ceph-block-main`. Use `local-path` only while Ceph has no OSDs — postgres then dies with the node that holds the volume.
- **Hosts:** `PUBLIC_UI_HOST` is `cloud.agentbarn.dev` (not `app` — that hostname stays on k3s). Product Grafana is `grafana-app.agentbarn.dev`, not cluster `grafana.agentbarn.dev`.
- **RBAC bootstrap:** the deploy kubeconfig is cluster-admin, so the workflow applies `k8s/agent-farm-user.yaml` (creates the namespace) before helmfile.
- **Release command:** set `RELEASE_TAG` to the new `vX.Y.Z` tag, then run this
  from the release commit already on `main`:

```bash
: "${RELEASE_TAG:?Set RELEASE_TAG to the new vX.Y.Z tag}"
git tag "$RELEASE_TAG"
git push origin "$RELEASE_TAG"
```

### Public GitHub variables

| Variable | Intended value |
|---|---|
| `PUBLIC_REGISTRY_URL` | `registry.agentbarn.dev` |
| `PUBLIC_REGISTRY_USERNAME` | platform registry user (`admin`) |
| `PUBLIC_API_HOST` | `api.agentbarn.dev` |
| `PUBLIC_UI_HOST` | `cloud.agentbarn.dev` |
| `PUBLIC_WEB_APP_URL` | `https://cloud.agentbarn.dev` |
| `PUBLIC_GRAFANA_HOST` | `grafana-app.agentbarn.dev` |
| `PUBLIC_HATCHET_HOST` | `jobs-cloud.agentbarn.dev`, the job engine dashboard's host. Unset keeps the dashboard on `kubectl port-forward` |
| `PUBLIC_SENDER_EMAIL` | `noreply@mail.agentbarn.dev` |
| `PUBLIC_AGENT_EMAIL_DOMAIN` | `agents.agentbarn.dev`. Unset leaves agent email inert and skips the Worker publish |
| `PUBLIC_AGENTBARN_TELEGRAM_BOT_USERNAME` | The public deployment's own bot, without `@`. Unset hides Agent Barn Telegram |
| `PUBLIC_ORGANIZATION_DEFAULT_AGENT_LIMIT` | How many Agents a non-trial Organization may run until a Platform Administrator saves a default on the platform settings page. Unset is 10 |
| `PUBLIC_STORAGE_CLASS` | `rook-ceph-block-main` (or `local-path` until Ceph OSDs exist) |
| `PUBLIC_AGENT_STORAGE_CLASS` | Unset: Agents use `PUBLIC_STORAGE_CLASS` |
| `PUBLIC_GARAGE_DATA_SIZE` | Unset: `10Gi`. Change it only with the [resize procedure](garage.md#resizing-the-data-volume) |

### Public GitHub secrets

Generate new values; do not paste k3s `POSTGRES_*` / signing keys. Encode a
kubeconfig portably with
`base64 < path/to/kubeconfig | tr -d '\n'`.

| Secret | What |
|---|---|
| `PUBLIC_KUBECONFIG_B64` | Talos kubeconfig (deploy identity) |
| `PUBLIC_POD_KUBECONFIG_B64` | Optional. API pod identity; defaults to the deploy kubeconfig |
| `PUBLIC_REGISTRY_PASSWORD` | `registry.agentbarn.dev` password |
| `PUBLIC_POSTGRES_APP_PASSWORD` | New |
| `PUBLIC_POSTGRES_LITELLM_PASSWORD` | New |
| `PUBLIC_POSTGRES_FIRECRAWL_PASSWORD` | New |
| `PUBLIC_LITELLM_MASTER_KEY` | New (`sk-` + random) |
| `PUBLIC_LITELLM_SALT_KEY` | New (`openssl rand -hex 32`). Never change it once set |
| `PUBLIC_SECRET_SIGNING_KEY` | New |
| `PUBLIC_AGENT_TOKEN_ENCRYPTION_KEY` | New Fernet key |
| `PUBLIC_PLATFORM_ADMIN_CREDENTIALS` | `email:password` (API policy: 8+, upper, lower, digit; `openssl rand -hex` is not enough) |
| `PUBLIC_GRAFANA_ADMIN_PASSWORD` | Product Grafana (not cluster Grafana) |
| `PUBLIC_MONITORING_WEB_PASSWORD` | Basic auth on Prometheus/Alertmanager; 12+ alphanumeric (`openssl rand -hex 16`) |
| `PUBLIC_FIRECRAWL_API_KEY` | New (this cluster's Firecrawl) |
| `PUBLIC_OPENROUTER_API_KEY` | Optional. Only until a Platform Administrator saves the key; see [OpenRouter key](#openrouter-key). Prefer a dedicated key so public traffic is not the testing quota |
| `PUBLIC_SLACK_ALERTS_WEBHOOK_URL` | `#alerts` or a public-specific channel |
| `PUBLIC_EMAIL_INBOUND_SECRET` | New (`openssl rand -hex 32`). Required once `PUBLIC_AGENT_EMAIL_DOMAIN` is set, and must differ from the staging and k3s values |
| `PUBLIC_AGENTBARN_TELEGRAM_BOT_TOKEN` | Optional. A bot created for this deployment only; never reuse the staging or k3s bot |
| `PUBLIC_STRIPE_SECRET_KEY` / `PUBLIC_STRIPE_WEBHOOK_SECRET` | Needed before payments can be turned on in the platform Billing settings. The live account's key and this deployment's webhook endpoint secret |

Shared with k3s (already present): `CLOUDFLARE_ACCOUNT_ID`,
`CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_WORKERS_TOKEN`,
`GOOGLE_CLOUD_CLIENT_SECRET`, and `ONEDRIVE_SYNC_CLIENT_SECRET` (with the
`ONEDRIVE_SYNC_CLIENT_ID` variable).

## Versioning and releases

The public product release is identified by a `vX.Y.Z` git tag, which pins the
API and UI images as one deployable bundle. Charts and runtime base images keep
independent versions:

- Chart `version` is the packaging version. Bump it when chart templates or values change, independently of application code.
- Add a [runtime change](../architecture/runtime-and-deployment.md#runtime-versions)
  when changing what the API delivers at pod start. A configuration-only change
  can signal an update without rebuilding an unchanged runtime image.
- `hermes-base/VERSION` and `openclaw-base/VERSION` identify immutable runtime
  image contents. Bump the matching file when its Dockerfile, upstream runtime
  pin, resolved `aai-cli` revision or other build dependency, or a file copied
  into the image changes.
  Both Dockerfiles pin the same `AAI_CLI_COMMIT` and apply matching
  `aai-token-url.patch` and `aai-apollo-routing.patch` files. The former preserves
  delegated Excel support for brokered Graph tokens and prevents unrelated
  environment-token fallback; the latter keeps Apollo health requests on the
  configured provider or gateway route.
  Changing either the commit or patch requires a new runtime version. Workflow, smoke-test, and runtime-plugin-only changes do not
  otherwise alter the image and need no version bump.

Rules:

- API and UI image tags are explicit deployment inputs (`API_IMAGE_TAG`, `UI_IMAGE_TAG`), not chart metadata.
- Bump chart versions late, ideally immediately before the PR, to reduce merge conflicts, when chart packaging actually changed.
- `../../.github/workflows/deploy.yml` builds API and UI images under moving environment tags and passes those tags into Helm via `API_IMAGE_TAG` and `UI_IMAGE_TAG`: `latest` on `main`, `latest-staging` on `staging`. Branch deploys no longer depend on chart `appVersion` bumps.
- **The API image is deployed by digest.** `api.yml` pushes it without a tag; `deploy.yml` passes `API_IMAGE_TAG=<moving tag>@sha256:<digest>` (a valid reference whose tag is ignored), runs the migration hook and rollout against that digest, and only then re-tags `latest`/`latest-staging` to it in `promote-api`. A failed migration therefore leaves the moving tag, and every pod restart, CronJob and restore-point job that resolves it, on the previous image. The re-tag copies a manifest and stores no layers; no per-deploy tag is created. When the API was not rebuilt, `resolve-env` pins the moving tag's current digest so the rendered spec matches the running one. If that lookup fails the plain tag is used, which rolls the API but never changes its image silently. The UI and the Hermes/OpenClaw base images keep their moving tags: the UI has no schema coupling, and the base images carry `VERSION` tags consumed by API-created pods. Rationale: [`../adr/2026-10-13-deploy-api-image-by-digest.md`](../adr/2026-10-13-deploy-api-image-by-digest.md).
- `promote-api` runs after a successful deploy when the API push produced a new digest, even when optional upstream jobs were skipped. It skips when no new API image was pushed, deployment did not succeed, or the run was cancelled.
- A run that fails after `deploy` but before `promote-api` is not a successful deploy, so it stays out of the change-detection baseline and the next run rebuilds the API. Re-run the failed run, or dispatch `deploy.yml`, to move the tag.
- Public hosted deploys (`../../.github/workflows/deploy-public.yml`) pin API/UI to the git tag (`vX.Y.Z`) on `registry.agentbarn.dev`. They never move k3s `latest` tags.
- Runtime `VERSION` tags MUST NOT be reused for different image contents:
  local loading skips a tag already present in k3d, and release workflows
  publish that exact tag. The workflows do not enforce registry immutability,
  so verify or bump the version before any published rebuild.
- Manual/bundled release flows also pass explicit API/UI tags rather than reading them from chart metadata.
- LiteLLM, PostgreSQL, and monitoring charts run upstream images; bump only chart `version` when their chart templates change.

Documentation-only changes do not change a service image and do not require a service image-tag change.

For the human-facing release title, benefit summary, upgrade notes, and generated
changelog, follow [release communication](repository-discovery.md#write-release-notes-for-users)
and use [the release-note template](../../.github/RELEASE_NOTES_TEMPLATE.md).
That editorial process does not change tag, image, or deployment rules.

## Monitoring stack

`../../helm/monitoring/` (plain namespace-scoped Prometheus + Grafana + Alertmanager) deploys with the regular Helmfile sync. Operational notes:

- Everything the chart renders is namespaced and it creates no RBAC objects at
  all (the tenant deployer may not create Roles/RoleBindings). Prometheus and
  kube-state-metrics run under the environment-selected tenant ServiceAccount,
  which must already have namespaced read; Grafana is the only ingress-exposed
  pod and runs without a ServiceAccount token. This is what makes the stack
  deployable on the shared cluster by the namespace-scoped deployer. Note the
  dashboards ConfigMap is deliberately not labeled `grafana_dashboard` — the
  cluster's central Grafana imports that label from every namespace.
- Required GitHub Actions config: secrets `SLACK_ALERTS_WEBHOOK_URL` (incoming webhook for `#alerts`), `GRAFANA_ADMIN_PASSWORD`, and `MONITORING_WEB_PASSWORD` / `STAGING_MONITORING_WEB_PASSWORD` (basic auth on Prometheus and Alertmanager, which agent pods can otherwise reach in-namespace; 12+ alphanumeric, e.g. `openssl rand -hex 16`); variable `GRAFANA_HOST` (DNS must resolve for the http01 challenge). The credits metric polls `GET /key` for the key's `limit_remaining`, using the OpenRouter key saved in Platform Admin settings, or the `OPENROUTER_API_KEY` secret while none is saved; for `OpenRouterCreditsLow` to be meaningful, set a credit limit on that key at openrouter.ai — an unlimited key reports `+Inf`.
- Volume alerts (AF-543, AF-544) warn when a volume has been 75% full for 15 minutes and are critical at 90%, the levels [environment health](../features/environment-health.md) shows. `AgentVolumeNearlyFull` reads the figures each Agent's health server reports; `PlatformVolumeNearlyFull` reads a `volume-stats` sidecar beside each postgres release, the Prometheus server and Alertmanager (`files/volume_stats.py`, `statvfs` on a read-only mount), and Garage's own `garage_local_disk_*` figures, which its NetworkPolicy lets the Prometheus server scrape. Recording rules in the `agent-barn.volumes` group put them all in one shape by claim name, for the platform and node alerts; `AgentVolumeNearlyFull` keeps reading the Agents' own series. Organizations also hear of their own Agents' volumes by email, from the API's `volume-alerts` job ([Agent storage sizes](../features/agent-storage-sizes.md#how-full-it-is)); `volumeAlerts.enabled: false` in the API chart turns those off for the whole deployment.
  - A figure counts for its volume only when it is no larger than 1.25 times the claim kube-state-metrics reports. On storage that doesn't enforce sizes (local-path, as on the shared k3s cluster) every volume reports its node's disk instead; those figures raise `NodeDiskNearlyFull`, once per node at the fullest figure on it. kube-state-metrics needs to read volume claims for any of this: the shared cluster's tenant Role allows it, and elsewhere `k8s/agent-farm-user.yaml` grants it (`deploy.sh` applies it). Without it every volume alert stays silent rather than alerting on a figure it can't place. The bound is the claim's request, since what a volume was given is on its PersistentVolume, which a tenant cannot read: where storage gives a volume much more than it asked for (a provider's minimum size), these alerts stay quiet, while environment health, which reads the claim's capacity, and the emails still see it.
  - A running Agent reports its volume only once it is updated to a healthz script that does. A volume nothing runs on reports nothing and does not alert.
- Monitoring verification and its prerequisites live in
  [`testing.md`](testing.md#verification-commands). CI selects
  `.github/workflows/monitoring.yml` for `helm/monitoring/**` changes.
- Agents that were already running before the monitoring deploy are invisible to Prometheus until stopped and started once: the `/metrics` sidecar script and the Service labels the agent scrape config relies on (`agentbarn.io/component`, `agent-name`, `org-name`) only apply when the API rebuilds the agent's resources in the start flow. When only the scrape label is missing (e.g. agents predating the agentfarm→agentbarn rebrand), no restart is needed — patch the Service labels in place, which does not disturb running pods: `kubectl -n NAMESPACE label svc -l agentfarm.io/component=agent agentbarn.io/component=agent --overwrite`.
- The product API also queries this Prometheus, for Agent CPU and memory ([`resource-usage.md`](../features/resource-usage.md)). helmfile passes `MONITORING_WEB_PASSWORD` straight to the `agentbarn-api` release (`prometheus.password`), so the API and the monitoring release always share one password, and rotating it rolls the API pods too. It is passed directly, not read from the `monitoring-web-auth` Secret, because the monitoring release deploys after the API. With the password unset, or Prometheus unreachable, the Resource usage views say so and everything else keeps working.
- Agents report CPU and memory from their healthz script, which ships in the Agent's ConfigMap. After a deploy that changes it, a running Agent shows "Update this agent to start reporting CPU and memory" (and "update available") until it is updated once, which restarts it. Add a [runtime change](../architecture/runtime-and-deployment.md#runtime-versions) when Agents must pick it up.

## Operational safety

- Treat signing-key and encryption-key rotation as migrations: existing tokens or encrypted values depend on the current keys.
- Treat a stricter provider content schema like a data migration too: every Agent start re-validates stored Agent Secrets and Shared Credentials, so rows saved under the old rule stop their Agents' starts (with a 400 naming the integration) until re-saved. Before deploying such a change, run `python -m api.scripts.check_secret_contents` in each environment's API pod. It is read-only, lists failing rows by id and provider without printing values, and exits non-zero when any fail.
- Verify migration and secret-hook behavior when changing API chart startup.
- Keep runtime/platform differences explicit when changing Hermes, OpenClaw, Slack, Teams, Telegram, or Discord deployment configuration.
- The content-free Communications operation journal is retained for
  `COMMUNICATION_JOURNAL_RETENTION_DAYS` days (default `31`, bounded to
  `1`–`3650`). Its supervisor prunes expired entries; changing this window is
  an operational configuration change, not a release-version change.
- On k3s, use `deploy.yml` rather than manually publishing mutable `latest` tags. Public hosted releases are git tags via `deploy-public.yml`.

### Environment health volume usage

- **Measuring platform volumes needs an opt-in, cluster-wide grant.** Environment health reads
  each volume's usage from each node's kubelet directly, on port 10250, which needs `get` on
  `nodes/stats`. That cannot be limited to a namespace: it shows every pod on every node, in
  every namespace, with its resource and volume figures (not logs, exec or port-forward, which
  the kubelet authorizes as `nodes/proxy`). It is never in a chart. Set
  `KUBELET_STATS_SERVICE_ACCOUNT` in `.env.deploy` to the ServiceAccount the API pod's
  kubeconfig (`POD_KUBECONFIG_B64`) authenticates as, and `deploy.sh` applies
  `k8s/kubelet-stats-reader.yaml` and binds it, and helmfile turns the read on in the API
  (`kubeletStats.enabled`); this needs cluster-admin. Without it, the API never contacts a
  kubelet, Agent
  volumes are measured from inside each Agent and platform volumes show as not measured. Do
  not grant it on the shared cluster. Check with `kubectl auth can-i get nodes
  --subresource=stats` against the pod's kubeconfig.
- **The kubelets must be reachable and prove who they are.** The API pod must reach each
  node's address (the pods' `hostIP`) on port 10250, and each kubelet's serving certificate
  must be signed by the cluster CA, as on k3s; the API's credentials are never sent to a
  kubelet it cannot verify. Where kubelets serve self-signed certificates, the source shows
  "could not be read" and the page falls back as without the grant. The kubelet caches its
  decisions, by default a refusal for 30 seconds and an allowance for 5 minutes, so a new
  grant can take 30 seconds to apply and a removed one keeps reading for up to 5 minutes.
  `nodes/proxy` does not stand in for `nodes/stats` here: a 1.35 kubelet refused stats to an
  account holding only `nodes/proxy`.

### Agent Restore Points

- **The API's cluster identity needs `batch/jobs` (`create`, `get`, `list`, `delete`) and
  `pods/log` (`get`).** Capture and restore run as Jobs, and their status and archive manifest
  are read back from the Job pod's logs. `k8s/agent-farm-user.yaml` and its staging sibling
  grant both, but the API pod authenticates with the kubeconfig in `POD_KUBECONFIG_B64`, not
  that ServiceAccount — on a cluster where those are different identities, verify with
  `kubectl auth can-i create jobs.batch` and `kubectl auth can-i get pods/log` against the
  pod's kubeconfig. Without `pods/log` a capture still runs but reports no archive size and a
  generic failure reason.
- **The Job runs as root** (uid 0) to read files owned by the runtime user and to restore
  ownership. It therefore requires a namespace that is not Pod Security `restricted`.
  `agent-farm` is labelled `privileged` by `k8s/agent-farm-user.yaml`; namespaces created
  out-of-band, including `agent-farm-staging`, inherit whatever the cluster defaults to.
- **On `local-path`, restore points are node-local and unreplicated.** Each restore point gets
  its own PVC, as large as the Agent's storage plus a margin (a tenth and 512Mi) and at least `RESTORE_POINT_SIZE`, provisioned on the node holding the Agent's
  volume. They do not survive loss of that node, and they consume real node disk — the bounds
  are `RESTORE_POINT_MAX_PER_AGENT` and `RESTORE_POINT_SCHEDULED_MAX_PER_AGENT`, which are per
  Agent and not per Organization. With scheduled snapshots on, plan for up to
  `scheduled max + max + 1` restore point volumes per Agent.
- **Per-environment sizing and retention.** `RESTORE_POINT_SIZE`, `RESTORE_POINT_MAX_PER_AGENT`,
  `RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES`, `RESTORE_POINT_SCHEDULED_MAX_PER_AGENT` and
  `RESTORE_POINT_SCHEDULE_MAX_CONCURRENT` are optional GitHub Variables: `STAGING_`-prefixed for
  staging, unprefixed for production (`deploy.yml`), and `PUBLIC_`-prefixed for the public
  deploy (`deploy-public.yml`). Unset leaves the Helmfile default from `.env.deploy.spec`.
  `make check-restore-points` fails if a deploy workflow stops passing one through.
- **Where archives are stored.** `RESTORE_POINT_STORAGE` decides where new restore point
  archives go: `pvc` (the default) gives each its own volume, as described above; `garage`
  streams each into the Agent's restore-point bucket in Garage. Restore points already
  stored stay readable and restorable after a switch either way. With `garage`, a capture,
  restore or scheduled snapshot is refused (`409`) when Garage is not configured, when the
  Agent's bucket would pass its quota, or when Garage would keep less free space than
  `RESTORE_POINT_GARAGE_MIN_FREE_BYTES`, and answered `503` when Garage can't be reached, as
  is deleting a restore point stored there; a scheduled run counts all of these as
  `skipped_storage`, and ends early when Garage does not answer.
  Each Job gets its own Garage key in a Secret the Job owns, so the API's kubeconfig needs
  `secrets` `create`, as it already has for Agent Secrets; Kubernetes removes the Secret with
  its Job. The jobs worker, which runs the restore point passes, loads
  `artifacts.existingSecret` and `artifacts.provisionerSecret` like the API does; set
  `artifacts.existingSecret` before switching.
- **Restore-point buckets in Garage.** `RESTORE_POINT_MAX_BYTES_PER_AGENT` (200 GiB) is each
  Agent's restore-point bucket quota and the most one capture may upload, and a change reaches
  an existing bucket at the Agent's next capture or restore;
  `RESTORE_POINT_GARAGE_MIN_FREE_BYTES` (20 GiB) is the free space Garage must keep after a
  capture, because artifacts share it; `RESTORE_POINT_S3_JOB_ENDPOINT_URL` (empty: the artifact
  endpoint) is Garage's S3 address as restore point Job pods reach it. `GARAGE_DATA_SIZE`
  (10Gi) is Garage's data volume, and changing it on an installed Garage follows the
  [resize procedure](garage.md#resizing-the-data-volume). These four and
  `RESTORE_POINT_STORAGE` are optional GitHub Variables with the same naming as above.
- **Moving existing restore points into Garage.** Restore points captured onto volumes stay
  there after the switch until they are moved. With `RESTORE_POINT_TRANSFER_ENABLED` on, each
  reconciliation run copies up to `RESTORE_POINT_TRANSFER_MAX_CONCURRENT` (1) of them into the
  Agent's bucket with a transfer Job (`rp-mv-<uuid>-<suffix>`) that mounts the old volume
  read-only, uploads the archive unchanged and checks it by reading it back. Ready restore
  points go, and so do failed restores whose snapshot is still intact; manual and pre-update
  ones first, then the oldest. Agents with a capture or restore running, or in a storage move
  or managed update, are skipped until a later run, and each move passes the same Garage
  capacity checks as a capture; one refused for space spends no attempt and says why in
  `transfer_error`. While a
  restore point is moving, restoring or deleting it answers `409` ("try again in a minute") and
  retention passes over it. A failed move is retried with a backoff that doubles from 10
  minutes and stops after `RESTORE_POINT_TRANSFER_MAX_ATTEMPTS` (5); those count as
  `transfers_given_up` in the reconciliation summary and as stopped moves on environment
  health, and their `transfer_error` says why. A moved restore point keeps its old volume for
  `RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS` (7, at least 1); after that a run deletes the volume and
  records `pvc_released_at`, but only once Garage is seen to hold the whole archive. When the
  copy is missing or damaged, the restore point goes back to its volume, which counts as a
  failed attempt (`archives_returned` in the reconciliation summary when its regular check finds it). Volumes are released only while transfers are on, so turning them off
  holds every kept volume for the rollback below. The four settings are optional GitHub
  Variables with the same naming as above. Run one pass by hand with
  `make transfer-restore-points`, which targets the cluster `make reconcile-restore-points` does.
- **Agent storage class.** `AGENT_STORAGE_CLASS` sets the StorageClass of Agent and restore
  point volumes only; the platform's own volumes (Postgres, Garage, Prometheus) keep
  `STORAGE_CLASS`. Unset, Agents use `STORAGE_CLASS` too. It is an optional GitHub Variable with
  the same `STAGING_`, unprefixed and `PUBLIC_` naming as above. Choose a class that enforces
  volume sizes, such as Ceph RBD: on `local-path` a volume's size is not a limit. A change
  applies to new volumes only; existing ones keep their class until they are moved.
- **Scheduled snapshots** come from the `restore-point-schedule` job on the [job engine](#job-engine)
  (every 5 minutes; `restorePoints.schedule.*`: `intervalMinutes` 360 with 0 to turn
  snapshots off, `maxPerAgent` 4, `maxConcurrent` 2; switch the job off with
  `restorePoints.schedule.enabled=false`). It uses the API's kubeconfig and needs the same Job and
  PVC permissions. Each run logs `Scheduled snapshot summary: in_flight started failed`. The
  oldest snapshots past each Agent's limits are deleted by the reconciliation job below.
  `maxConcurrent` exists because each capture Job's 512Mi memory limit counts against the
  namespace's `limits.memory` quota. The worker stops a pass after 280s, so one that never
  finishes cannot hold its quota or keep later passes from starting: the engine runs one pass of a
  job at a time and drops a tick that finds one in flight. Run one pass by hand with `make snapshot-restore-points`.
- Restore point rows resolve from live Job status when they are read, and a
  `restore-point-reconciliation` job resolves the ones nobody reads. It runs every 10 minutes
  on the [job engine](#job-engine) (disable with `restorePoints.reconciliation.enabled=false`),
  one pass at a time, each stopped by the worker after 540s (above its own 120s budget). It
  needs the same `batch/jobs` and PVC permissions as the API pod because the jobs worker mounts
  the same kubeconfig. Run one pass by hand with `make reconcile-restore-points`, which targets
  whatever `K8S_KUBECONFIG_PATH` and `K8S_NAMESPACE` point at — check both before invoking it
  against a shared cluster.
- **The reconciler deletes storage**, so watch its first few runs in staging before trusting the
  schedule. Each run logs a one-line summary: `claimed`, `resolved`, `replays_attempted`,
  `volumes_missing`, `orphans_deleted`, `orphans_unidentified`, `trimmed_agents`, the Garage
  maintenance and transfer counts, and `failed`. It
  also applies restore point retention, deleting the oldest snapshots and automatic backups past
  each Agent's limits, which is why it must stay enabled even with scheduled snapshots off. A non-zero
  `orphans_unidentified` means resources carrying the component label that match neither route
  below, which the sweep refuses to touch — investigate rather than ignore, because nothing will
  ever reclaim them. A climbing `failed` means rows are being claimed and not resolved, which is
  where to look first if volumes stop being reclaimed.
- **Reclamation identifies a resource by its `agentbarn.io/restore-point-id` label, falling back
  to its name.** The label is not enough on its own: resources created before chart `0.10.0` do
  not carry it. The names are generated by `builders/restore_point.py`
  (`restore-point-<uuid>`, `rp-cap-<uuid>`, `rp-res-<uuid>-<suffix>`, `rp-mv-<uuid>-<suffix>`), so parsing one back is
  exact rather than a guess. Before deploying `0.10.0` to a cluster that already has restore
  points, `kubectl get pvc,job -l agentbarn.io/component=restore-point -L
  agentbarn.io/restore-point-id` shows what the first sweep will newly be able to act on —
  anything with an empty last column was previously inert and is now reclaimable if no row owns
  it.
- The sweep is deliberately conservative in three further ways, so a stale database or a bad
  listing cannot empty the namespace: a resource younger than
  `RESTORE_POINT_ORPHAN_MIN_AGE_SECONDS` is left alone, deletions are capped at
  `RESTORE_POINT_ORPHAN_DELETE_LIMIT` per run, and a failed or empty PVC listing fails no rows at
  all. A large backlog therefore drains over several runs rather than one.

#### Moving an environment's restore points into Garage

Each step is a GitHub Variable change and a deploy, with the `STAGING_`, unprefixed or
`PUBLIC_` names above. Staging goes first, then production, then the public deploy.

1. **Size Garage.** Garage must hold every Agent's restore points as well as artifacts:
   for each Agent, its largest archive times `RESTORE_POINT_SCHEDULED_MAX_PER_AGENT +
   RESTORE_POINT_MAX_PER_AGENT + 1`, summed, plus what artifacts use, plus 20% headroom
   and `RESTORE_POINT_GARAGE_MIN_FREE_BYTES`. The first term, with 4 and 5 as the two
   limits:

   ```sql
   SELECT pg_size_pretty(sum(largest) * (4 + 5 + 1))
   FROM (
     SELECT rp.agent_id, max(rp.archive_bytes) AS largest
     FROM agent_restore_point rp JOIN agent a ON a.id = rp.agent_id
     WHERE a.deleted_at IS NULL AND rp.archive_bytes IS NOT NULL
     GROUP BY rp.agent_id
   ) sizes;
   ```

   Grow the data volume with the [resize procedure](garage.md#resizing-the-data-volume)
   if it is smaller. Check that `RESTORE_POINT_MAX_BYTES_PER_AGENT` is above each Agent's
   share of the same sum.
2. **Switch new restore points.** Set `RESTORE_POINT_STORAGE=garage`. Watch captures and
   scheduled snapshots for a few days on environment health; refused ones show there.
3. **Move the rest.** Set `RESTORE_POINT_TRANSFER_ENABLED=true`. Environment health's Garage
   card counts restore points still on volumes, moving, kept volumes and stopped moves. Raise
   `RESTORE_POINT_TRANSFER_MAX_CONCURRENT` only if the namespace memory quota allows another
   768Mi Job.
4. **Clear stopped moves.** Read `transfer_error` on rows with
   `transfer_attempts >= RESTORE_POINT_TRANSFER_MAX_ATTEMPTS`, fix the cause, then set their
   `transfer_attempts` back to 0 so the next run tries again. A restore point whose volume is
   gone cannot be moved; it is listed with the stopped moves, so delete it once its owner agrees.
   Rows with a `transfer_error` and fewer attempts are waiting: for a retry, or for space in
   Garage or in the Agent's own limit.
5. **Done** when environment health shows no restore points on volumes and, after the grace
   period, no kept volumes. Then list what is left in the cluster with
   `kubectl get pvc -l agentbarn.io/component=restore-point`. A failed safety copy
   (`PRE_RESTORE`, `FAILED`, no `archive_bytes`) is never moved or counted, and may be the only
   copy of files its restore wiped: ask the Agent's owner before deleting one.

**Rollback while the old volumes are kept:** set `RESTORE_POINT_STORAGE=pvc` and
`RESTORE_POINT_TRANSFER_ENABLED=false`, deploy, then run
`make return-restore-points-to-volumes` against the environment's database and cluster. It
refuses while transfers are on in your own settings or in any Deployment there, and when the
namespace shows no restore point volumes. It logs how many stay in Garage because their
volume is gone or being deleted, or they are being restored; run it again for the last kind. Every moved restore point that still holds its volume reads from that volume again.
Its copy stays in the Agent's bucket, uncounted against the quota, and goes when the restore
point is deleted; moving it again overwrites it. Restore points whose volume was already
released stay in Garage, which every version since the switch can read.

### Business Action backfill

Ingest records Business Actions only for Tool Calls it completes after the Business Value
release (see [`../features/business-value.md`](../features/business-value.md)). The backfill
classifies the history that already exists. Nothing calls it from a router, and no CronJob
runs it.

- The `agentbarn-api` chart runs it on every install and upgrade, including a client's
  `./deploy.sh`, as the plain Job `<release>-business-action-backfill-<revision>`
  (`helm/agentbarn-api/templates/business-action-backfill-job.yaml`). It starts after the
  `-migrate` hook, in its own pod with `worker.resources`, and stops after
  `businessValue.backfill.activeDeadlineSeconds`.
  - It is not a Helm hook, so `--wait` (Helm 3 and 4, and `helmfile sync --wait`) neither
    waits for it nor fails the deploy when it fails.
  - The next upgrade deletes the previous revision's Job, so the latest run's logs stay
    readable: `kubectl -n <namespace> logs job/<release>-business-action-backfill-<revision>`.
  - To re-run it, redeploy. `businessValue.backfill.enabled: false` turns it off.
- Never run it with `kubectl exec` in the API container: on local k3d that OOM-killed the
  API container at its 512Mi limit.
- Locally, `make backfill-business-actions` runs the same entry point against whatever
  `DB_CONNECTION_URL` points at, so check that value before invoking it.
- It walks completed `terminal` and `exec` Tool Calls in id order, `BACKFILL_BATCH_SIZE`
  (50) per batch, because each row carries its full stored result.
  - It infers each action's status from the stored result, never from the Tool Call's own
    status.
  - It writes each batch in its own transaction, so an interrupted run keeps the batches it
    finished.
- It is safe to re-run. For each Tool Call it makes the stored rows match the current
  catalogue, keyed on `(tool_call_id, ordinal)`, and it never changes a row's `status`:
  - It inserts rows that are missing.
  - It updates `integration`, `resource`, `verb`, `is_write`, and `outcome_type` (and
    `updated_at`) only on rows whose mapping actually changed.
  - It deletes rows the catalogue no longer produces, for example a path that is now ignored,
    including every row of a Tool Call that now classifies to nothing.
- A re-run with no catalogue change writes nothing and reports `recorded=0 removed=0`.
- Each run logs one summary line: `scanned`, `recorded` (rows inserted or changed), `removed`,
  `failed`. A non-zero `failed` means the classifier raised for those Tool Calls, whose ids are
  logged individually. They are skipped, not retried, and keep their stored rows.
- Classifier code changes that alter how a command is split into invocations can shift
  ordinals. The backfill then deletes and re-inserts those Tool Calls' rows with new ids
  instead of updating them.

## Workflow execution (WF02)

Text execution has no environment feature flag and does not require object storage.
File inputs and published outputs need READY Agent artifact storage. Update
and restart existing Agents to load the current trigger and artifact CLI. Workflow
attempt receipts are added lazily to the existing PVC SQLite journal; retain that
journal to preserve dispatch deduplication across restarts. Failed/expired attempts
block for inspection rather than replaying possible external effects. Parked runs
keep file pins until cancellation; see the [file workflow contract](../features/agent-workflows.md#file-workflow-inputs-and-results).
Before running saved workflows, apply the migration. The Agent chosen for a run must be running,
and Agents started before this release must be restarted once so their trigger
server can accept workflow steps. Each step runs as a session in that Agent, under
its tools, Integrations, approval mode and spend limits. No runtime image pinning,
extra Jobs or network policy are involved.

The event worker sends each step to the Agent's trigger server (port 8082) through
the Kubernetes client, so it needs the same cluster access as the API. Helm mounts
the operator kubeconfig Secret read-only at `/etc/kubeconfig` into both workloads
and sets `K8S_NAMESPACE` to the release namespace and `K8S_KUBECONFIG_PATH` to
`/etc/kubeconfig/kubeconfig`. `kubeconfigSecretName` selects the Secret, defaulting
to `<release>-kubeconfig`. Compose mounts the local k3d kubeconfig. Run
`make check-workflows` to verify the rendered cluster-access wiring.
The event worker's handlers also start and stop Agents: quarantining a Bot restarts
its Parent Agent. A start builds the Agent's workload from the API's settings, so
Helm gives the worker what a start needs (`agentbarn-api.agentStartEnv` and
`agentbarn-api.agentStartEnvFrom`): the runtime images, namespace, kubeconfig and
artifact endpoint. Without them the runtime image is empty and the cluster rejects
the Agent's Deployment. The API's helpers add the memory settings key and the Garage
management token to these, which the worker does not hold.
`make check-restore-points` fails if the worker's environment drifts from the API's.
`WORKFLOW_RUNTIME_BASE_URL` is the callback endpoint Agent pods use for step
handoff and outcome reports. Helm defaults it to the release's API Service on port
8000; `workflows.runtimeBaseUrl` can override it and Helmfile maps the environment
value. Local Compose derives it from `API_PORT` through `host.docker.internal`.

Workflow limits and text retention are hard coded in
`api/domains/workflows/config.py`; they are not environment or Helm options.
Workflow admission has no active-run concurrency cap. Runs execute as sessions
in the Agent chosen for each run and share its resources. Waiting for an unreachable Agent consumes
the attempt deadline. Non-successful Agent dispatch responses are logged with
the run identity and HTTP status. A 404 on the workflow step route indicates an
older trigger server; pause and start that Agent to load the current configuration.

The `workflow-maintenance` job runs once per minute. It uses the existing
operator kubeconfig seam, reconciles up to 100 active runs, asks Agents to stop
fenced sessions and expires text content from up to 100 settled runs per pass.
Event workers dispatch immediately after committed workflow transitions; the
scheduled pass recovers missed wakeups and unreachable Agents. Run `make reconcile-workflows`
for the same bounded pass against an explicitly selected cluster. Inputs,
checkpoint summaries and content-bearing history expire under the module-owned
history retention period; run metadata/status remains.

The unreleased migration `a38901e8a003` follows `c32e42bb0396`, adding run, attempt,
checkpoint and history records with scope/pin constraints. No-op merge revision
`f8740a67b788` joins it with staging head `a4e9c2d7b615`. No-op merge
`b9e32d74a610` joins that lineage with the later staging head `3bbf2465b9cb`
to preserve one head. No live schema change is performed by this work. Do not downgrade a populated execution schema: it
drops the ledger. Existing aggregate deletion cascades workflow-owned records.
AF-415 adds shared Agent file metadata, private byte storage and run/step
attachments to this execution model. The [artifact contract](../features/agent-artifacts.md)
and [Garage operations guide](garage.md) own storage configuration, migrations
and rollback.

Migration `e4b439a1c7d2` follows `3f9f88255e3b` and moves workflows from their
Agent to the Organization, recording the Agent on each run instead. It needs no
Agent update or restart. Its downgrade is lossy and deletes workflows and runs
that the earlier one-Agent model cannot hold; take a backup first. The
[feature specification](../features/agent-workflows.md#organization-ownership-migration-af-439)
owns the column changes and the exact downgrade behavior.

Migration `8f8ee3274532` follows `b7e2c41d9a63` and adds `workflow_run_chat_origin`,
where a run started from an Agent's chat records the Connection, location, thread and
Member it came from. It needs no Agent update or restart. Its downgrade drops the
table, and with it where those runs came from; the runs themselves are kept. The
[feature specification](../features/agent-workflows.md#workflows-from-an-agents-chat)
owns the table and its guard. Merge revision `2f13caf07d0d` joins it with the rest of
the workflows via Agent history, which follows the Slack Links migration `89c5ac64845c`, so the
history keeps a single head.

## Workflow authoring (WF01)

Workflows are on for every installation once migrated; there is no Platform
setting, environment or Helm override to turn them off. The Organization's Tier
decides whether new workflows can be added or run. Migration `463f987cd60d`
drops the former Platform workflow setting; rolling it back restores the setting
with authoring on. Natural-language
draft generation is deferred to a separate PR, with no model setting or provider
credential required for manual building. The [feature specification](../features/agent-workflows.md)
owns the product contract.

No runtime image, worker, storage service or cluster permission is added for
workflow authoring.

Migration `cb14de9a231b` (after `463f987cd60d`) adds the Send approval requests
setting, off for every existing workflow, and the per-request Slack message table.
The event worker posts the messages with the run's Agent's Slack Connection; it
reaches Slack as the API already does and builds the link from `WEB_APP_URL` in the
shared Secret, so no chart change is needed. Rolling it back drops the setting and the table; messages already posted
stay in Slack unchanged. See the [feature specification](../features/agent-workflows.md#send-approval-requests).

Migration `e4b7c2a91d53` (after `7d1e5a9c3b20`) extends it to Approval steps and to
the run's initiator: it adds `approval_notice_recipient` (`slack_user` for every
existing workflow) and the notice's `step_approval_id`, `recipient` and
`membership_id`. No chart or Agent change is needed. Rolling it back deletes
notices about Approval steps or the run's initiator and turns off workflows that send
to the run's initiator without a chosen user; messages already posted stay in Slack. Merge revision
`cedffd50dc9e` joins it with the workflows via Agent head `2f13caf07d0d`, so the history keeps a single head.

Migration `a38801c6e001` adds the authoring tables and immutable-version trigger
after `c42e91b7a603`, preserving existing Agent data. Use `make check-migrations`
and the migrated WF01 API contracts before rollout. Migration `a38802d7f002`
follows it and creates the singleton Platform workflow setting, which
`463f987cd60d` drops. Merge revision
`c32e42bb0396` joins that workflow branch with staging head `d72b85f19c40`;
merge revision `49e4d8bea6de` joins it with the later staging head `517d402a59fd`,
so fresh installs and upgrades retain a single migration head. Downgrading only
that migration removes the saved choice and restores the environment default;
workflow definitions and versions remain. Schema downgrade of WF01 drops
WF01 records and is appropriate only for a disposable/empty installation or an
explicitly approved data-removal operation; take a backup before intentional
removal. Release versions are unchanged until release preparation is requested.

## Agent artifact storage (Garage)

The [Garage operations guide](garage.md) owns persistent local setup, cluster
installation/bootstrap, credential separation, TLS, backups, recovery, verification
and storage rollback. [Agent artifacts](../features/agent-artifacts.md) owns the
publication, access, immutable-reference, link and retention contracts. Storage is
required by normal local Compose startup, which includes Garage and the artifact
maintenance worker without a profile. The product API starts explicit provisioning
requests asynchronously; maintenance recovers pending requests and purges files.
There is no separate provisioner workload. The feature still supports text-only
operation when storage is unavailable. Use the guide's explicit local commands; never point
disposable tests or bootstrap commands at an installation's retained storage.
