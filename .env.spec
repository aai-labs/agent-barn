POSTGRES_USER=your_postgres_user
POSTGRES_PASSWORD=your_postgres_password
POSTGRES_DB=your_database_name
POSTGRES_PORT=5432

# Required by host-run tools — `make migrate`, `make dev-api`, `make dev-worker`
# — which read this directly; the config has no default and doesn't assemble
# it from POSTGRES_* (api/core/config.py: db_connection_url). `./run.sh` doesn't
# need this set correctly: compose overrides it to the in-network `db` hostname.
DB_CONNECTION_URL=postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:${POSTGRES_PORT}/${POSTGRES_DB}

# Optional: the host port of the local PgBouncer the containers connect through
# (docs/architecture/connection-pooling.md). Default 6432. Host-run tools use the direct
# DB_CONNECTION_URL above; point it at this port to pool them the same way, and then run
# migrations with ALEMBIC_DB_URL set to the direct URL.
# PGBOUNCER_PORT=6432

API_PORT=8000
ENVIRONMENT=local
WEB_APP_URL=http://localhost:3000

# Optional: the base URL of the Agent Barn MCP Endpoint and its OAuth URLs, which AI
# apps such as Claude connect to. Unset uses WEB_APP_URL; set it only when apps must
# reach this install at another address.
# MCP_PUBLIC_BASE_URL=https://agentbarn.example.com

# Optional: the base URL callers use to reach this API, shown as the Agent Webhook
# and Teams Connection webhook URLs. Local runs derive http://localhost:${API_PORT},
# so set this only when an outside caller needs a reachable address — a tunnel, say.
# API_EXTERNAL_URL=https://your-tunnel.example.com

# Optional: Redis is only needed to run the event delivery worker/reconciler
# locally (`make redis-up`, `make dev-worker`); defaults to localhost:6379.
REDIS_PORT=6379
REDIS_URL=redis://localhost:6379/0

SECRET_SIGNING_KEY=replace_with_a_secure_random_value
# The password must satisfy the API's own policy — at least 8 characters with an
# uppercase letter, a lowercase letter and a digit (see
# api/domains/auth/password_validation.py). Deliberately left non-compliant
# (no uppercase, no digit) so startup fails with "500: Error while
# initializing startup data" until you replace it — this is a real login
# credential, not a value you want silently accepted as-is on a publicly
# bound API.
PLATFORM_ADMIN_CREDENTIALS=admin@example.com:replace_with_a_secure_password

# Optional: if unset, email delivery is disabled and send attempts are logged. All three
# are required for delivery. Transactional mail goes through Cloudflare Email Sending.
# The token needs the "Email Sending: Edit" permission on the account below, and
# SENDER_EMAIL's domain must be onboarded and Verified there or Cloudflare rejects sends.
# Each environment sends from its own `mail.`-style subdomain to keep sending reputation
# off the root domain. Example: noreply@mail.agentbarn.dev
CLOUDFLARE_ACCOUNT_ID=
CLOUDFLARE_API_TOKEN=
SENDER_EMAIL=

# Product analytics (PostHog) defaults to on. Local stacks report as
# installation_environment=local with a local-<id> name; set false to opt out.
ANALYTICS_ENABLED=true

# Optional: per-Agent email addresses. Unset leaves the Email platform refusing new
# Communication Connections; nothing else changes. Both are required on top of the three
# values above. AGENT_EMAIL_DOMAIN must be onboarded for BOTH Email Routing and Email
# Sending in the same Cloudflare account (e.g. agents.agentbarn.dev).
# EMAIL_INBOUND_SECRET is the bearer token the inbound Email Worker presents; generate
# with `openssl rand -hex 32` and set the same value as a Wrangler secret on the Worker.
AGENT_EMAIL_DOMAIN=
EMAIL_INBOUND_SECRET=
# Bytes of emailed files one agent address may store in any 24 hours (default 100 MiB); 0 keeps none.
EMAIL_ATTACHMENT_DAILY_BYTES=104857600

# Optional: Agent Barn's own Telegram bot, shared by every Organization. Unset hides
# the Agent Barn Telegram platform; bring-your-own Telegram is unaffected. Create the
# bot with @BotFather and use a separate bot per environment. Both are required.
AGENTBARN_TELEGRAM_BOT_TOKEN=
AGENTBARN_TELEGRAM_BOT_USERNAME=
# Optional. Where the Communications process delivers linked users' messages to an
# Agent's Telegram webhook; defaults to the Agent's in-cluster Service on port 8443.
AGENTBARN_TELEGRAM_RUNTIME_WEBHOOK_URL=
# Optional. Calls per second Agents may make through the shared bot, in total
# (default 25, under Telegram's limit of about 30) and per Organization (default 5).
AGENTBARN_TELEGRAM_BOT_RATE_PER_SECOND=
AGENTBARN_TELEGRAM_ORGANIZATION_RATE_PER_SECOND=

# Optional: shared Google OAuth 2.0 "Web application" client for the Gmail
# "Authenticate with Google" flow. If unset, the flow is disabled. Register
# "<WEB_APP_URL>/api/v1/integrations/google/callback" as an authorized redirect URI.
GOOGLE_CLOUD_CLIENT_ID=
GOOGLE_CLOUD_CLIENT_SECRET=

# Optional: multi-tenant Microsoft Entra app for Organization OneDrive sync. If
# unset, OneDrive sync is unavailable. Register
# "<WEB_APP_URL>/api/v1/integrations/sync-provider/onedrive/callback" as a Web redirect URI
# (Microsoft requires HTTPS unless the host is localhost). Permissions: application
# Sites.Selected; delegated Sites.FullControl.All, Sites.Read.All, openid, profile.
ONEDRIVE_SYNC_CLIENT_ID=
ONEDRIVE_SYNC_CLIENT_SECRET=

# Kubernetes client
# Path to kubeconfig file. If unset, tries in-cluster auth then ~/.kube/config.
K8S_KUBECONFIG_PATH=
K8S_NAMESPACE=agent-farm
# StorageClass for PVCs (Postgres + agent pods). Empty falls through to the
# cluster's default StorageClass. aai-labs default is local-path; set to a
# network-replicated class (e.g. rook-ceph-block-main, GKE premium-rwo) for
# node-loss durability. Note: changing this on an existing Postgres deployment
# requires a data migration (StatefulSet volumeClaimTemplates are immutable).
STORAGE_CLASS=
# Whether STORAGE_CLASS holds a volume to the size it asks for. local-path (k3d)
# does not; true only for Ceph RBD or cloud disks.
STORAGE_ENFORCES_SIZE=false

# ── Restore points ──
# Full image ref the capture/restore Job runs. It must be the SAME build as the
# API that creates the Job: the archive exclusion sets ship with that code, and
# a stale image could archive the plaintext provider-token store the current one
# excludes. In Kubernetes the chart wires this from its own image values; set it
# by hand only when running the API outside the chart.
API_IMAGE=
# The smallest a restore point's own PVC may be. Each one otherwise holds the
# Agent's storage (its Agent Storage Size, or more if its volume already has
# more) plus a margin, so a capture fits where sizes are enforced.
RESTORE_POINT_SIZE=1Gi
# Restore points kept per Agent outside the schedule. A user's own capture is
# refused at the limit; backups taken before an update or a restore are never
# refused, and the oldest of them is removed once the limit is passed. Failed
# captures release their volume and are not counted.
RESTORE_POINT_MAX_PER_AGENT=5
# Deadlines for the capture and restore Jobs. Restore does a capture's work plus
# an extraction, so it is given longer.
RESTORE_POINT_CAPTURE_TIMEOUT_SECONDS=900
RESTORE_POINT_RESTORE_TIMEOUT_SECONDS=1800
# Scheduled snapshots of running Agents: one every this many minutes (0 turns them
# off), this many kept per Agent, and at most this many running at once.
RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES=360
RESTORE_POINT_SCHEDULED_MAX_PER_AGENT=4
RESTORE_POINT_SCHEDULE_MAX_CONCURRENT=2
# Where new restore point archives go: pvc (a volume each) or garage (the Agent's
# bucket). Archives already stored stay readable either way.
RESTORE_POINT_STORAGE=pvc
# Restore-point buckets in Garage: each Agent's bucket quota and the most one
# capture may upload, and the free space Garage must keep after a capture, both in
# bytes (200 GiB, 20 GiB).
RESTORE_POINT_MAX_BYTES_PER_AGENT=214748364800
RESTORE_POINT_GARAGE_MIN_FREE_BYTES=21474836480
# Garage's S3 endpoint as restore point Job pods reach it. Locally the Jobs run in
# k3d, which reaches the Compose Garage only through the forwarder that
# docker/k3d/k3d-up.sh starts. Empty uses ARTIFACT_S3_ENDPOINT_URL.
RESTORE_POINT_S3_JOB_ENDPOINT_URL=http://garage-s3.k3d.internal:3900
# Moving restore points still on volumes into Garage (reconciliation runs it):
# on or off, transfers at once, tries per restore point, and the days a moved
# restore point keeps its old volume so the move can be undone.
RESTORE_POINT_TRANSFER_ENABLED=false
RESTORE_POINT_TRANSFER_MAX_CONCURRENT=1
RESTORE_POINT_TRANSFER_MAX_ATTEMPTS=5
RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS=7
# Managed updates: how long the new pod has to report ready before the update
# rolls back to the captured restore point, and how often it is checked. The
# window includes pulling the new image. Defaults to 600 and 5 when unset.
# AGENT_UPDATE_READY_TIMEOUT_SECONDS=600
# AGENT_UPDATE_READY_POLL_SECONDS=5

# Agents
# Full image ref for agent pods, e.g. {REGISTRY_URL}/agentbarn-openclaw-base:{VERSION}
AGENT_IMAGE=
# Fernet key for encrypting Slack tokens at rest. Generate with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
AGENT_TOKEN_ENCRYPTION_KEY=
# Name of the k8s imagePullSecret for the agent container image registry.
# Example: registry-pull-secret
AGENT_IMAGE_PULL_SECRET=
# LiteLLM proxy URL used by the API for key generation. Example: http://localhost:4000 (local port-forward)
LITELLM_BASE_URL=
# LiteLLM proxy URL injected into agent pods as LITELLM_BASE_URL. Example: http://litellm:4000
AGENT_LITELLM_BASE_URL=
# Name of the k8s Secret containing LITELLM_MASTER_KEY. Defaults to "litellm".
LITELLM_SECRET_NAME=litellm
# Percentages of an Organization's LLM limit at which its Owners and Admins are
# notified. Comma separated, 1-100. Empty uses the default.
ORGANIZATION_LLM_BUDGET_ALERT_THRESHOLDS=80,100
# Required. Model spend limit (USD) a new Organization starts with; a Platform
# Administrator changes it per Organization afterwards. Existing Organizations without
# a limit are given it by the AF-337 migration. For "no practical limit", use a very
# large amount.
ORGANIZATION_DEFAULT_LLM_BUDGET_USD=
# Required. Model spend limit (USD) an Agent is held to until its Organization sets a
# default or the Agent its own. Must not exceed ORGANIZATION_DEFAULT_LLM_BUDGET_USD.
AGENT_DEFAULT_LLM_BUDGET_USD=
# The platform's idle autostop until a Platform Administrator saves one: whether a running
# Agent nobody has used is stopped, and after how many days at most (1-90). Empty is true
# and 7.
AGENT_IDLE_AUTOSTOP_ENABLED=
AGENT_IDLE_AUTOSTOP_DAYS=
# Whether the daily agent-leftover-report job also removes the Kubernetes objects of up to
# ten Agents it proves deleted, volumes included. Empty is false: it only reports.
AGENT_LEFTOVER_CLEANUP_ENABLED=
# Administrator sets its own on the Organization's page, until a Platform
# Administrator saves a default on the platform settings page. Empty is 10.
ORGANIZATION_DEFAULT_AGENT_LIMIT=
# Buying credit and subscribing to paid Tiers with Stripe, once a Platform Administrator
# turns payments on in the platform Billing settings (they can't without both). Use a Stripe
# sandbox's secret key (sk_test_…) locally; STRIPE_WEBHOOK_SECRET is the whsec_… that
# `stripe listen --forward-to localhost:<api port>/api/v1/billing/stripe/webhook` prints.
STRIPE_SECRET_KEY=
STRIPE_WEBHOOK_SECRET=

# Lets an Owner subscribe to a paid Tier with a pretend payment, so Tiers can be shown
# without a payment provider. Leave false anywhere customers pay.
TIERS_MOCK_PAYMENTS=false
# Platform default model for Agents without a model of their own, in Organizations without
# their own default, until a Platform Administrator saves one in Platform Settings; after that
# it is no longer read. Format: litellm/openrouter/<slug>
AGENT_DEFAULT_MODEL=litellm/openrouter/z-ai/glm-5.2
# Decision model used until a Platform Administrator chooses one, as {connection slug}/{model id}.
# DECISION_DEFAULT_MODEL=openrouter/typesafe/jev-1.14
# API callback address Agent pods use to report workflow step outcomes. Local compose
# derives it from API_PORT; deployments default to the in-cluster API service.
# WORKFLOW_RUNTIME_BASE_URL=

# Optional. OpenRouter API key LiteLLM routes with, and the API uses for the credit
# balance (cost page and metrics) and to look up costs LiteLLM missed, until a
# Platform Administrator saves a key in Platform Admin settings. The model
# catalogue is fetched without it.
OPENROUTER_API_KEY=
# Comma-separated fnmatch globs limiting which OpenRouter models the picker offers,
# e.g. "z-ai/glm-5.2,openai/gpt-5*". Empty offers the full catalogue.
AGENT_MODEL_ALLOWLIST=

# ── Local Kubernetes (k3d) dev environment ──────────────────────────────────
# Only needed to run agents locally (`./run.sh` sets this up for you).
# See README → "Local Kubernetes (k3d) dev environment".

# Admin key for the local LiteLLM proxy, e.g. sk-$(openssl rand -hex 16).
# The API reads it from the litellm Secret that docker/k3d/k3d-up.sh seeds.
LITELLM_MASTER_KEY=
# Encrypts the provider keys LiteLLM stores in its database, e.g.
# $(openssl rand -hex 32). A different value cannot decrypt them. Set once and
# never change it.
LITELLM_SALT_KEY=

# Full image refs the agent pods request. Each tag must equal the matching
# openclaw-base/VERSION and hermes-base/VERSION; docker/k3d/k3d-load-images.sh
# (run automatically by ./run.sh) builds and imports under exactly these tags.
# These supersede AGENT_IMAGE above, which the API no longer reads.
OPENCLAW_IMAGE=
HERMES_IMAGE=

# In-container path to the kubeconfig, for the API started by `./run.sh`.
# ./run.sh sets this automatically. Leave empty if you're not using k3d.
API_K8S_KUBECONFIG_PATH=

# Optional. How the API inside Docker reaches LiteLLM; defaults to the compose
# service (http://litellm:4000). LITELLM_BASE_URL above is host-facing
# (127.0.0.1) and inside the container would resolve to the container itself.
API_LITELLM_BASE_URL=

# Optional. Host port the ingest API is published on for agent pods to push
# telemetry to; defaults to 8001. (`make dev-api` takes API_DEV_PORT/INGEST_PORT
# as make variables on the command line, not from here.)
INGEST_PORT=

# Optional. Host port for the Communications gateway. Agent pods reach it
# through host.docker.internal; defaults to 8002.
COMMUNICATIONS_PORT=

# Credential gateway. Integration Plugins decide how each provider is routed.
# Agent pods in local k3d reach it through this distinct host-published port.
GATEWAY_PORT=8004
CREDENTIAL_GATEWAY_BASE_URL=http://host.docker.internal:8004/gateway/v1

# Optional. Host port for the egress proxy.
EGRESS_PROXY_PORT=3128

# Optional. Local Prometheus for the Resource usage views. `make dev-monitoring`
# generates PROMETHEUS_PASSWORD here; once it is set the API in Docker looks for
# Prometheus on the host at PROMETHEUS_PORT (default 9090), which is where
# `make forward-prometheus` publishes it. Leave all three empty to run without it:
# the views then say resource usage is not configured.
PROMETHEUS_PASSWORD=
PROMETHEUS_PORT=
# Overrides the URL the API container uses, e.g. for a Prometheus somewhere else. A
# host-run API (`make dev-api`) does not use compose, so set PROMETHEUS_URL instead,
# e.g. http://localhost:9090.
API_PROMETHEUS_URL=
# Optional. Lets environment health read each node's kubelet for how full volumes
# are. Set it to true only where the API's account may `get nodes/stats`
# (k8s/kubelet-stats-reader.yaml); otherwise platform volumes are not measured.
KUBELET_STATS_ENABLED=false

# Memory gateway. Choose a port distinct from API_PORT and other local services.
# The backend is configured
# separately; its shared key must never be injected into Agent runtime Secrets.
MEMORY_PORT=8003
# Optional. How the Docker-run product API reaches the gateway's read-only memory
# viewer; defaults to the compose service (http://memory:8003/memory/view/v1).
MEMORY_VIEW_BASE_URL=
HINDSIGHT_BASE_URL=
HINDSIGHT_API_KEY=
# Optional gateway recall deadlines in seconds: automatic (`low` budget) and
# explicit `agentbarn-memory recall` (`mid`/`high`). See docs/features/agent-memory.md.
# HINDSIGHT_RECALL_TIMEOUT_SECONDS=10
# HINDSIGHT_EXPLICIT_RECALL_TIMEOUT_SECONDS=18
# Internal model/key settings credential; generate separately from Hindsight API auth.
MEMORY_RUNTIME_SERVICE_KEY=
MEMORY_LITELLM_KEY_HASHES=
# Optional initial model; shared by the API default and Hindsight startup.
# MEMORY_DEFAULT_MODEL=openrouter/openai/gpt-4.1-mini
# Active key SHA-256 hash when several attribution hashes are retained.
# Compose infers it for one hash; enabled Helmfile derives it from the current key.
# MEMORY_LITELLM_ACTIVE_KEY_HASH=
# Optional local backend (COMPOSE_PROFILES=local-hindsight). Use generated
# URL-safe database/auth secrets and a dedicated, budgeted LiteLLM virtual key.
# HINDSIGHT_BASE_URL=http://hindsight:8888 when this profile is enabled.
COMPOSE_PROFILES=
HINDSIGHT_DB_PASSWORD=

# Private Agent artifacts; the server derives a fixed bucket name from each Agent UUID.
# An empty endpoint retains text-only operation. Download links use the existing WEB_APP_URL.
ARTIFACT_S3_ENDPOINT_URL=
# No installation-wide data credentials or workload-identity fallback.
# Per-Agent data secrets are encrypted with AGENT_TOKEN_ENCRYPTION_KEY in PostgreSQL.
# ARTIFACT_PROVISIONER_URL/TOKEN belong only to API provisioning and artifact cleanup.
# Generated in ignored .garage/provisioner*.env files; never put them in this shared file.
ARTIFACT_RUNTIME_BASE_URL=http://host.docker.internal:8000/api/v1/agent-artifacts/runtime
ARTIFACT_MAX_BYTES=26214400
ARTIFACT_LINK_MAX_SECONDS=3600
ARTIFACT_RETENTION_DAYS=30

# Persistent Garage and artifact-purge run in Compose; API background work provisions requested Agent storage.
# ./run.sh prepares private storage automatically; no profile is needed.
# make garage-up works independently of k3d/model providers. Control-plane credentials
# stay in ignored .garage/provisioner*.env; application.env contains no storage keys.
# Bootstrap appends non-secret GARAGE_SAVED_* settings to .env; do not edit those.
# Set these only on first initialization; otherwise stored values are reused.
# Optional loopback operator/native port override (default 3900), not a download port.
GARAGE_S3_PORT=
# Legacy name: internal native/operator S3 endpoint, not a public browser URL.
# Defaults to http://127.0.0.1:<saved port>; Compose uses garage:3900.
GARAGE_PUBLIC_ENDPOINT=

# Optional job engine (docs/guidelines/operations.md#job-engine). `make jobs-up` starts it
# and writes HATCHET_CLIENT_TOKEN here; leave it empty until then.
HATCHET_CLIENT_TOKEN=
# Dashboard port on loopback (default 8888) and its administrator password, read only
# when the engine first starts (default Admin123!!).
# HATCHET_PORT=8888
# HATCHET_ADMIN_PASSWORD=
# Comma-separated job names the jobs worker runs; empty runs all of them.
JOBS_ENABLED=
