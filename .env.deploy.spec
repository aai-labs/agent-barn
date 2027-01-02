# Configuration for ./deploy.sh (helmfile sync).
# Copy to .env.deploy and fill in. .env.deploy is gitignored.

# ── Cluster access ───────────────────────────────────────────────────────────
# Kubeconfig on THIS machine that helm/helmfile use to reach the cluster.
# For k3s: copy /etc/rancher/k3s/k3s.yaml somewhere readable and point here.
KUBECONFIG=$HOME/.kube/config

# Target namespace. Defaults to agent-farm. helmfile reads this, so every release
# (plus its secrets/services/ingresses) lands here. For a separate STAGING stack,
# set NAMESPACE=agent-farm-staging, use the -staging image tags below, and point
# deploy.sh's `kubectl apply` line at k8s/agent-farm-user.staging.yaml.
NAMESPACE=agent-farm

# Optional. Lets the environment health page measure every volume (platform ones
# too) by reading the kubelet. Set it to the ServiceAccount, in NAMESPACE, that
# the API pod's kubeconfig (POD_KUBECONFIG_B64) authenticates as, e.g.
# agent-farm-user. Needs cluster-admin to apply, and lets that account read every
# kubelet's stats (each pod's resource and volume figures, in all namespaces; no
# logs or exec), so see k8s/kubelet-stats-reader.yaml before setting it.
# Setting it also turns the read on in the API; left empty, the API never contacts
# the kubelets. Leave empty to skip: Agent volumes are still measured from inside
# each Agent.
KUBELET_STATS_SERVICE_ACCOUNT=

# ── Container registry ───────────────────────────────────────────────────────
REGISTRY_PREFIX=registry.k8s.aai-labs.com
REGISTRY_SERVER=registry.k8s.aai-labs.com
REGISTRY_USERNAME=
REGISTRY_PASSWORD=

# Image repository names under REGISTRY_PREFIX. Defaults match the internal
# registry. The client release bundle ships these set to api/ui/hermes-base/
# openclaw-base under REGISTRY_PREFIX=clients.registry.k8s.aai-labs.com/agent-barn.
API_IMAGE_REPOSITORY=agentbarn-api
UI_IMAGE_REPOSITORY=agentbarn-ui
HERMES_IMAGE_REPOSITORY=agentbarn-hermes-base
OPENCLAW_IMAGE_REPOSITORY=agentbarn-openclaw-base

# ── Image tags (pin explicit images for a manual deploy) ─────────────────────
# GitHub Actions branch deploys set API/UI image tags automatically to the
# environment's moving tag (`latest` on main, `latest-staging` on staging).
# These values matter for manual deploy.sh / release-bundle usage, where you
# still pin explicit tags.
API_IMAGE_TAG=0.13.0
UI_IMAGE_TAG=0.13.0
OPENCLAW_IMAGE_TAG=0.4.0
HERMES_IMAGE_TAG=0.1.0

# ── Postgres (app DB) ────────────────────────────────────────────────────────
POSTGRES_APP_USER=agentfarm
POSTGRES_APP_PASSWORD=
POSTGRES_APP_DB=agentfarm

# ── Postgres (LiteLLM DB) ────────────────────────────────────────────────────
POSTGRES_LITELLM_USER=litellm
POSTGRES_LITELLM_PASSWORD=
POSTGRES_LITELLM_DB=litellm

# Hindsight is always deployed. Supply distinct database/auth secrets and an
# internal settings key for operator-run syncs; CI reads these from GitHub Secrets.
HINDSIGHT_DB_PASSWORD=
HINDSIGHT_API_KEY=
# Internal model/key settings credential; generate separately from Hindsight API auth.
MEMORY_RUNTIME_SERVICE_KEY=
# Retired backend LiteLLM key SHA-256 hashes, comma separated (current hash is derived).
MEMORY_LITELLM_KEY_HASHES=
# Optional initial model; shared by the API default and Hindsight startup.
# MEMORY_DEFAULT_MODEL=openrouter/openai/gpt-4.1-mini
# Active key SHA-256 hash when several attribution hashes are retained.
# Compose infers it for one hash; deployment loads it from the hook-generated hash Secret.

# ── LiteLLM + OpenRouter ─────────────────────────────────────────────────────
# Any strong secret prefixed with sk-; LiteLLM uses it to mint agent-scoped
# virtual keys. Pick once and keep it stable. Generate with:
#   echo "sk-$(openssl rand -hex 24)"
LITELLM_MASTER_KEY=
# Encrypts the provider keys LiteLLM stores in its database. A different value
# cannot decrypt them, so set it once and never change it. Generate with:
#   openssl rand -hex 32
LITELLM_SALT_KEY=
# Optional. Real key from your OpenRouter dashboard (sk-or-...), not generated
# locally. Used until a Platform Administrator saves a key in Platform Admin
# settings; leave it empty once one is saved.
OPENROUTER_API_KEY=

# ── API secrets ──────────────────────────────────────────────────────────────
SECRET_SIGNING_KEY=
# Fernet key. Generate once and keep it stable, or stored tokens can't decrypt:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
AGENT_TOKEN_ENCRYPTION_KEY=
# Format: email:password
PLATFORM_ADMIN_CREDENTIALS=admin@example.com:
ENVIRONMENT=local

# ── Transactional email (Cloudflare Email Sending) ───────────────────────────
# Leave blank to disable email delivery; sends are logged and no-op. All three are
# required for delivery. The token needs the "Email Sending: Edit" permission, and
# SENDER_EMAIL's domain must be a Verified sending domain in the Cloudflare account.
CLOUDFLARE_ACCOUNT_ID=
CLOUDFLARE_API_TOKEN=
SENDER_EMAIL=

# ── Product analytics (PostHog) ──────────────────────────────────────────────
# Sends business events (agent and membership changes) to Agent Barn's PostHog.
# On by default for deployment installs.
# Set false to opt out. See docs/features/product-analytics.md for what is sent.
ANALYTICS_ENABLED=true
# Privacy: user email and name are never sent.
# The WEB_APP_URL hostname labels this install in PostHog.

# ── Per-Agent email addresses ────────────────────────────────────────────────
# Leave blank to keep the Email platform disabled; Agent Barn then refuses new Email
# Communication Connections and nothing else changes. Both are required on top of the
# three values above.
# AGENT_EMAIL_DOMAIN must be onboarded for BOTH Email Routing and Email Sending in the
# same Cloudflare account, e.g. agents.agentbarn.dev.
# EMAIL_INBOUND_SECRET is the bearer token the inbound Email Worker presents. Generate
# with `openssl rand -hex 32` and set the same value as a Wrangler secret on the Worker.
AGENT_EMAIL_DOMAIN=
EMAIL_INBOUND_SECRET=

# ── URLs / ingress hosts ─────────────────────────────────────────────────────
# Hostnames the ingress serves. Point DNS (or /etc/hosts) at the cluster.
API_HOST=api.agentbarn.local
UI_HOST=agentbarn.local
WEB_APP_URL=http://agentbarn.local
# Optional: the base URL of the Agent Barn MCP Endpoint and its OAuth URLs, which AI
# apps such as Claude connect to. Unset uses WEB_APP_URL; set it only when apps must
# reach this install at another address.
# MCP_PUBLIC_BASE_URL=https://agentbarn.example.com

# ── Google OAuth (AF-153, AF-368) ────────────────────────────────────────────
# Shared Google OAuth 2.0 "Web application" client for "Sign in with Google" and
# the Gmail "Authenticate with Google" flow. Leave blank to disable both. Register
# both "<WEB_APP_URL>/api/v1/auth/google/callback" and
# "<WEB_APP_URL>/api/v1/integrations/google/callback" as authorized redirect URIs.
GOOGLE_CLOUD_CLIENT_ID=
GOOGLE_CLOUD_CLIENT_SECRET=
# How many Agents an Organization that is not a trial may run, unless a Platform
# Administrator sets its own, until a Platform Administrator saves a default on the
# platform settings page (which then wins). Empty is 10. The deploy workflows read
# ORGANIZATION_DEFAULT_AGENT_LIMIT, STAGING_ORGANIZATION_DEFAULT_AGENT_LIMIT and
# PUBLIC_ORGANIZATION_DEFAULT_AGENT_LIMIT (GitHub Variables) for their environments.
ORGANIZATION_DEFAULT_AGENT_LIMIT=
# Buying credit with Stripe. A Platform Administrator turns payments on in the platform
# Billing settings, which needs both secrets; a webhook secret without the secret key
# stops the API booting. The webhook is served whenever its secret is set, payments on
# or off. The deploy workflows read the STRIPE_SECRET_KEY / STRIPE_WEBHOOK_SECRET GitHub
# Secrets (prefixed STAGING_ or PUBLIC_ for those environments). The webhook endpoint is
# <API host>/api/v1/billing/stripe/webhook, listening for checkout.session.completed,
# checkout.session.async_payment_succeeded, refund.created, refund.updated, refund.failed,
# charge.dispute.funds_withdrawn and charge.dispute.funds_reinstated.
STRIPE_SECRET_KEY=
STRIPE_WEBHOOK_SECRET=

# ── OneDrive sync ───────────────────────────────────────────────────
# Multi-tenant Microsoft Entra app for Organization OneDrive sync. Leave blank to
# disable. Register "<WEB_APP_URL>/api/v1/integrations/sync-provider/onedrive/callback" as a
# Web redirect URI (Microsoft requires HTTPS unless the host is localhost).
# Permissions: application Sites.Selected; delegated Sites.FullControl.All,
# Sites.Read.All, openid, profile.
ONEDRIVE_SYNC_CLIENT_ID=
ONEDRIVE_SYNC_CLIENT_SECRET=

# ── Ingress TLS ──────────────────────────────────────────────────────────────
# cert-manager ClusterIssuer that signs the api/ui ingress certs. cert-manager
# is required. letsencrypt-http01 needs a publicly reachable host, so for a
# local cluster install cert-manager and create a self-signed/CA ClusterIssuer,
# then set its name here.
INGRESS_CLUSTER_ISSUER=letsencrypt-http01

# ── Storage ──────────────────────────────────────────────────────────────────
# Empty falls through to the cluster's default StorageClass. k3s default is
# local-path. Set to a network-replicated class for node-loss durability.
STORAGE_CLASS=local-path
# StorageClass for Agent and restore point volumes only. Empty uses
# STORAGE_CLASS. Pick a class that enforces volume sizes (a block storage class
# such as Ceph RBD, not local-path) so one Agent can't fill a node's disk.
# Changing it affects new volumes only; existing ones keep their class until
# they are moved.
AGENT_STORAGE_CLASS=
# Whether the Agents' storage class (AGENT_STORAGE_CLASS, else STORAGE_CLASS)
# holds a volume to the size it asks for. local-path does not, so leave false
# there and the product warns that Agents can store more than their storage
# size; true for Ceph RBD or cloud disks.
STORAGE_ENFORCES_SIZE=false

# ── Restore points ───────────────────────────────────────────────────────────
# The smallest a restore point's own PVC may be; each otherwise holds the
# Agent's storage plus a margin. On local-path these volumes are node-local and unreplicated:
# a restore point does not survive loss of the node holding the agent's volume.
RESTORE_POINT_SIZE=1Gi
# Manual restore points retained per Agent. The Job image is not configured here
# — the chart derives it from the API image so both are always the same build.
RESTORE_POINT_MAX_PER_AGENT=5
# Scheduled snapshots of running Agents: one every this many minutes (0 turns them
# off), this many kept per Agent, and at most this many running at once.
RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES=360
RESTORE_POINT_SCHEDULED_MAX_PER_AGENT=4
RESTORE_POINT_SCHEDULE_MAX_CONCURRENT=2
# Where new restore point archives go: pvc (a volume each) or garage (the Agent's
# bucket). Archives already stored stay readable either way.
RESTORE_POINT_STORAGE=pvc
# Restore-point buckets in Garage: each Agent's bucket quota and the most one
# capture may upload, and the free space Garage must keep after a capture, in
# bytes (200 GiB, 20 GiB).
RESTORE_POINT_MAX_BYTES_PER_AGENT=214748364800
RESTORE_POINT_GARAGE_MIN_FREE_BYTES=21474836480
# Garage's S3 endpoint as Job pods reach it. Empty uses the artifact endpoint.
RESTORE_POINT_S3_JOB_ENDPOINT_URL=
# Moving restore points still on volumes into Garage (reconciliation runs it):
# on or off, transfers at once, tries per restore point, and the days a moved
# restore point keeps its old volume so the move can be undone.
RESTORE_POINT_TRANSFER_ENABLED=false
RESTORE_POINT_TRANSFER_MAX_CONCURRENT=1
RESTORE_POINT_TRANSFER_MAX_ATTEMPTS=5
RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS=7
# Garage's data volume, shared by artifacts and restore point archives. Changing it
# on an installed Garage needs the resize procedure in docs/guidelines/garage.md.
GARAGE_DATA_SIZE=10Gi
# The deploy workflows read each of these from an optional GitHub Variable of the
# same name, prefixed STAGING_ on staging and PUBLIC_ on the public deploy (e.g.
# STAGING_RESTORE_POINT_SCHEDULED_MAX_PER_AGENT). Unset means the value above.

# ── Firecrawl ────────────────────────────────────────────────────────────────
# API key used by the Firecrawl server (TEST_API_KEY) and agents (FIRECRAWL_API_KEY).
# Same value serves both sides. Generate with: openssl rand -hex 24
FIRECRAWL_API_KEY=
# Optional: random key protecting the BullMQ admin dashboard. Defaults to '@'.
# Not needed for production since Firecrawl is on ClusterIP (internal only).
# FIRECRAWL_BULL_AUTH_KEY=
# Optional: memory limits for the Firecrawl API and its RabbitMQ queue. Empty keeps
# the chart defaults (3Gi and 1Gi). Raise them if either container is OOMKilled.
# Never set them below the chart's memory requests (2Gi and 256Mi): Kubernetes
# rejects a pod whose request exceeds its limit.
FIRECRAWL_API_MEMORY_LIMIT=
FIRECRAWL_RABBITMQ_MEMORY_LIMIT=

# ── Postgres (Firecrawl DB) ──────────────────────────────────────────────────
POSTGRES_FIRECRAWL_USER=firecrawl
POSTGRES_FIRECRAWL_PASSWORD=
POSTGRES_FIRECRAWL_DB=firecrawl

# ── Model picker (AF-128) ────────────────────────────────────────────────────
# Comma-separated fnmatch globs limiting OpenRouter models, e.g. z-ai/glm-5.2,openai/gpt-5*
# Empty offers the full catalogue.
AGENT_MODEL_ALLOWLIST=
# Optional: Agent Barn's own Telegram bot for this environment. The token is a GitHub
# secret (STAGING_/PUBLIC_ variants per environment), the username a variable. Unset
# hides the Agent Barn Telegram platform. Never reuse one bot across environments.
AGENTBARN_TELEGRAM_BOT_TOKEN=
AGENTBARN_TELEGRAM_BOT_USERNAME=
# Default model. Format: litellm/openrouter/<slug>
# e.g. litellm/openrouter/z-ai/glm-5.2. Empty uses the API's built-in default.
AGENT_DEFAULT_MODEL=

# ── Optional ─────────────────────────────────────────────────────────────────
# Kubeconfig the API pod uses to manage agent workloads. Defaults to base64 of
# $KUBECONFIG (deploy.sh derives it). Set only if the API pod must use a
# different identity or cluster than this deploy.
# POD_KUBECONFIG_B64=

# Garage credentials for CI are GitHub Secrets; see docs/guidelines/garage.md.
# For deploy.sh, prepare the fixed Kubernetes Secrets and Garage layout first.
# Maintenance defaults to enabled.
ARTIFACT_PURGE_ENABLED=

# Job engine. The hatchet release is always installed: it creates its role and database
# on postgres-app, makes its own passwords (kept in the `hatchet` Secret), and runs every
# periodic job. It needs no setting.
#
# Optional: a hostname for its dashboard, e.g. hatchet.k8s.example.com. Set, the release
# adds an Ingress on that host with a cert-manager (letsencrypt-http01) certificate, so
# DNS must already point it at the cluster. The dashboard can trigger and cancel jobs
# and is protected only by the administrator password, so leave it empty unless that is
# acceptable; empty, reach it with `kubectl port-forward svc/hatchet 8888:8888`. Set,
# Platform environment health also links to it.
# HATCHET_HOST=
