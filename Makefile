COMPOSE := docker compose -f compose.yml
RUNTIME ?= hermes

.PHONY: \
	check-api-probes \
	check-egress \
	check-workflows \
	check-restore-points \
	check-agent-models \
	reconcile-workflows \
	setup run stop stop-clean test-api-runtime test-integration-isolation \
	restart-ui \
	dev-api dev-ingest dev-communications dev-gateway dev-memory dev-ui dev-worker dev-sync-engine jobs-up dev-monitoring reconcile reconcile-restore-points transfer-restore-points return-restore-points-to-volumes snapshot-restore-points reconcile-llm-budgets run-llm-budget-alerts run-volume-alerts run-tier-sweep run-agent-autostop run-anomaly-checks run-activity-review stripe-setup-tiers report-message-counts backfill-business-actions forward-teams forward-triggers forward-telegram forward-prometheus seed-event-deliveries seed-costs seed-agent-overrides seed-anomaly-history migrate merge-heads rollback makemigrations test-api test-ui lint-ui check-ui check-ui-image coverage check-api check-migrations check-monitoring check-memory fix-api test check fix \
	db-up db-down db-logs db-restart redis-up redis-down redis-logs purge-agent-memory

# One-command local dev: validates .env, brings up k3d + LiteLLM, loads agent
# images (skipping any already in the cluster), migrates, starts the app
# stack in Docker with hot reload, and follows logs. See run.sh for details.
run:
	@./run.sh

# Stops containers; DB/redis data and the k3d cluster survive.
stop:
	@./stop.sh

# Stops containers and deletes the k3d cluster (images will need reloading on
# the next `make run`). Volumes are never touched.
stop-clean:
	@./stop.sh --clean

# Restarts the UI dev server without rebuilding its image or restarting the
# rest of the local stack.
restart-ui:
	$(COMPOSE) restart ui

# One-time project bootstrap: installs deps for api + ui and creates a local
# .env from the tracked template if one doesn't already exist.
setup:
	cd api && uv sync
	cd web && bun install
	@test -f .env || cp .env.spec .env
	@echo "Setup complete. Fill in .env, then run: ./run.sh"

# Non-docker commands

# Agent pods in k3d push telemetry back through the host, so the pod-facing URL
# has to override the in-cluster default (which only resolves when the API runs
# in k8s). Same value as compose.
INGEST_PORT ?= 8001
INGEST_BASE_URL ?= http://host.docker.internal:$(INGEST_PORT)/ingest/v1
COMMUNICATIONS_PORT ?= 8002
MEMORY_PORT ?= 8003
MEMORY_BASE_URL ?= http://host.docker.internal:$(MEMORY_PORT)/memory/v1
# The host-run API reaches the viewer directly, not through the pod-facing host hop.
MEMORY_VIEW_BASE_URL ?= http://localhost:$(MEMORY_PORT)/memory/view/v1
COMMUNICATIONS_BASE_URL ?= http://host.docker.internal:$(COMMUNICATIONS_PORT)/communications/v1
GATEWAY_PORT ?= 8004
CREDENTIAL_GATEWAY_BASE_URL ?= http://host.docker.internal:$(GATEWAY_PORT)/gateway/v1
EGRESS_PROXY_PORT ?= 3128
EGRESS_PROXY_URL ?= http://host.docker.internal:$(EGRESS_PROXY_PORT)
# Overridable so a second worktree can run its own stack without port clashes.
API_DEV_PORT ?= 8000
# Host-run API processes relay runtime-owned Teams through the local
# `forward-teams` port-forward. Compose uses its own host.docker.internal value.
TEAMS_RUNTIME_WEBHOOK_URL ?= http://localhost:3978/api/messages
# Same for Agent Webhook dispatch through the local `forward-triggers` port-forward.
AGENT_TRIGGER_URL ?= http://localhost:8082/agent-triggers/v1/invocations
# Same for Agent Barn Telegram forwarding through the local `forward-telegram` port-forward.
AGENTBARN_TELEGRAM_RUNTIME_WEBHOOK_URL ?= http://localhost:8443/telegram

# Runs Ingest, Communications, Memory, and the credential gateway alongside the main app
# has the same service topology as Docker and Helm. The trap kills every child
# on Ctrl-C; stray listeners otherwise break the next run confusingly.
dev-api:
	@cd api && \
	trap 'kill 0' EXIT INT TERM; \
	uv run python -m fastapi dev ingest_main.py --host 0.0.0.0 --port $(INGEST_PORT) & \
	AGENTBARN_TELEGRAM_RUNTIME_WEBHOOK_URL=$(AGENTBARN_TELEGRAM_RUNTIME_WEBHOOK_URL) uv run python -m uvicorn api.communications_main:app --app-dir .. --host 0.0.0.0 --port $(COMMUNICATIONS_PORT) --reload --timeout-graceful-shutdown 5 & \
	uv run python -m uvicorn api.memory_main:app --app-dir .. --host 0.0.0.0 --port $(MEMORY_PORT) --reload --no-access-log & \
	uv run python -m fastapi dev gateway_main.py --host 0.0.0.0 --port $(GATEWAY_PORT) & \
	CREDENTIAL_GATEWAY_BASE_URL=$(CREDENTIAL_GATEWAY_BASE_URL) EGRESS_PROXY_URL=$(EGRESS_PROXY_URL) INGEST_BASE_URL=$(INGEST_BASE_URL) COMMUNICATIONS_BASE_URL=$(COMMUNICATIONS_BASE_URL) MEMORY_BASE_URL=$(MEMORY_BASE_URL) MEMORY_VIEW_BASE_URL=$(MEMORY_VIEW_BASE_URL) TEAMS_RUNTIME_WEBHOOK_URL=$(TEAMS_RUNTIME_WEBHOOK_URL) AGENT_TRIGGER_URL=$(AGENT_TRIGGER_URL) uv run $(if $(wildcard .garage/application.env),--env-file ../.garage/application.env,) $(if $(wildcard .garage/provisioner-host.env),--env-file ../.garage/provisioner-host.env,) python -m fastapi dev main.py --host 0.0.0.0 --port $(API_DEV_PORT)

# Ingest on its own — `make dev-api` already starts it; use this to run or
# restart the telemetry sink independently.
# --host 0.0.0.0 is required: the default loopback bind is unreachable from pods.
dev-ingest:
	cd api && uv run python -m fastapi dev ingest_main.py --host 0.0.0.0 --port $(INGEST_PORT)

# Communications on its own — `make dev-api` already starts it.
dev-communications:
	cd api && AGENTBARN_TELEGRAM_RUNTIME_WEBHOOK_URL=$(AGENTBARN_TELEGRAM_RUNTIME_WEBHOOK_URL) uv run python -m uvicorn api.communications_main:app --app-dir .. --host 0.0.0.0 --port $(COMMUNICATIONS_PORT) --reload --timeout-graceful-shutdown 5

dev-memory:
	cd api && uv run uvicorn api.memory_main:app --app-dir .. --host 0.0.0.0 --port $(MEMORY_PORT) --reload --no-access-log

check-memory:
	cd api && uv run python scripts/check_memory_charts.py

check-api-probes:
	cd api && uv run --frozen python scripts/check_api_probes.py

check-egress:
	cd api && uv run --frozen python scripts/check_egress_chart.py

check-workflows:
	cd api && uv run --frozen python scripts/check_workflow_charts.py

check-restore-points:
	cd api && uv run --frozen python scripts/check_restore_point_charts.py

check-agent-models:
	cd api && uv run --frozen python scripts/check_agent_model_charts.py

check-hatchet:
	cd api && uv run --frozen python scripts/check_hatchet_chart.py

# Local runtime-owned Teams: the API (Docker or host) cannot reach Agent Services
# in k3d, so expose one Agent's webhook port on the host. Re-run after the pod
# restarts. Usage: make forward-teams AGENT=<agent-uuid>
forward-teams:
	@test -n "$(AGENT)" || { echo "usage: make forward-teams AGENT=<agent-uuid>"; exit 1; }
	KUBECONFIG=.k3d/kubeconfig-host.yaml kubectl -n agent-farm port-forward --address 0.0.0.0 svc/agent-$(AGENT) 3978:3978

# Local Agent Webhooks: same reason as forward-teams, for the private trigger
# listener. Re-run after the pod restarts. Usage: make forward-triggers AGENT=<agent-uuid>
forward-triggers:
	@test -n "$(AGENT)" || { echo "usage: make forward-triggers AGENT=<agent-uuid>"; exit 1; }
	KUBECONFIG=.k3d/kubeconfig-host.yaml kubectl -n agent-farm port-forward --address 0.0.0.0 svc/agent-$(AGENT) 8082:8082

# Local Agent Barn Telegram: same reason as forward-teams, for the private Telegram
# webhook. Re-run after the pod restarts. Usage: make forward-telegram AGENT=<agent-uuid>
forward-telegram:
	@test -n "$(AGENT)" || { echo "usage: make forward-telegram AGENT=<agent-uuid>"; exit 1; }
	KUBECONFIG=.k3d/kubeconfig-host.yaml kubectl -n agent-farm port-forward --address 0.0.0.0 svc/agent-$(AGENT) 8443:8443

# Local Prometheus for the Resource usage views: installs the real monitoring chart
# into the k3d cluster (needs helm and kubectl on the host). See README, "Resource
# usage (local Prometheus)".
dev-monitoring:
	@bash docker/k3d/k3d-monitoring.sh

# The API (in Docker) cannot resolve k3d cluster DNS, so it reaches Prometheus through
# this host port-forward. Re-run it after the pod restarts.
PROMETHEUS_PORT ?= 9090
forward-prometheus:
	KUBECONFIG=.k3d/kubeconfig-host.yaml kubectl -n agent-farm port-forward --address 0.0.0.0 svc/monitoring-prometheus-server $(PROMETHEUS_PORT):80

# Credential gateway on its own — `make dev-api` already starts it.
dev-gateway:
	cd api && uv run python -m fastapi dev gateway_main.py --host 0.0.0.0 --port $(GATEWAY_PORT)

dev-ui:
	cd web && bun run dev

dev-worker:
	cd api && uv run dramatiq api.worker_app --path .. --processes 1 --threads 4 --watch .

dev-sync-engine:
	cd api && uv run python -c "from api.sync_engine_main import main; main()"

# Start the job engine (Hatchet) and the jobs worker, which run every periodic job. ./run.sh
# runs this too. See docs/guidelines/operations.md#job-engine.
jobs-up:
	@bash docker/hatchet/jobs-up.sh

# One-shot reconciliation pass; production runs this on a CronJob schedule.
reconcile:
	cd api && uv run python -m api.domains.events.reconciliation

# One-shot restore point reconciliation; production runs this on a CronJob schedule.
# Deletes restore point Jobs and PVCs that no row owns, against whatever cluster
# K8S_KUBECONFIG_PATH and K8S_NAMESPACE point at. Invoked the same way the CronJob
# does it: `python -m` would re-import the module and break the injector bindings.
reconcile-restore-points:
	cd api && PYTHONPATH=.. uv run $(if $(wildcard .garage/application.env),--env-file ../.garage/application.env,) $(if $(wildcard .garage/provisioner-host.env),--env-file ../.garage/provisioner-host.env,) python -c "from api.domains.restore_points.reconciliation import main; main()"

# One pass moving restore points from their volumes into Garage; reconciliation runs it
# on its schedule once RESTORE_POINT_TRANSFER_ENABLED is on.
transfer-restore-points:
	cd api && PYTHONPATH=.. uv run $(if $(wildcard .garage/application.env),--env-file ../.garage/application.env,) $(if $(wildcard .garage/provisioner-host.env),--env-file ../.garage/provisioner-host.env,) python -c "from api.domains.restore_points.transfer import main; main()"

# Rollback during the grace period: points moved restore points back at the volumes they still
# hold. Needs the environment's cluster as well as its database: it refuses while
# RESTORE_POINT_TRANSFER_ENABLED is on here or in any Deployment there, and skips volumes that
# are gone or being deleted.
return-restore-points-to-volumes:
	cd api && PYTHONPATH=.. uv run python -c "from api.domains.restore_points.transfer import return_to_volumes_main; return_to_volumes_main()"

snapshot-restore-points:
	cd api && PYTHONPATH=.. uv run $(if $(wildcard .garage/application.env),--env-file ../.garage/application.env,) $(if $(wildcard .garage/provisioner-host.env),--env-file ../.garage/provisioner-host.env,) python -c "from api.domains.restore_points.scheduling import main; main()"

# Finishes storage moves whose API process went mid-move, as the storage-move-resume CronJob does.
resume-storage-moves:
	cd api && uv run python -c "from api.domains.agents.storage_move_resume import main; main()"

# Records how full each Agent's volume is and emails its Organization once it reaches a new level,
# as the volume-alerts CronJob does.
run-volume-alerts:
	cd api && uv run python -c "from api.domains.agents.volume_alerts import main; main()"

# Same bounded controller/retention pass as the deployment's workflow CronJob.
reconcile-workflows:
	cd api && uv run python -c "from api.domains.workflows.maintenance import main; main()"

# Both run as CronJobs in a deployment; these are the same passes by hand. Named to
# match `reconcile`, not `check-*`: they mutate the proxy and send notifications,
# unlike every other check-* target, which is static verification.
purge-agent-memory:
	cd api && uv run python -c "from api.domains.agent_memory.purge import main; main()"

reconcile-llm-budgets:
	cd api && uv run python -c "from api.domains.organizations.llm_budget_reconciliation import main; main()"

run-llm-budget-alerts:
	cd api && uv run python -c "from api.domains.organizations.llm_budget_alerts import main; main()"

# One pass of the Tier sweep: ends demo subscription periods that have run out, ends
# subscriptions past their payment grace period, and applies Tier Holds whose choosing time is
# up. The jobs worker runs it every five minutes as tier-sweep.
run-tier-sweep:
	cd api && uv run python -c "from api.domains.subscriptions.sweep import main; main()"

# One idle autostop pass: stops running Agents nobody has used for their Organization's
# idle window. The jobs worker runs it daily as agent-autostop.
run-agent-autostop:
	cd api && uv run python -c "from api.domains.agents.idle_autostop import main; main()"

# One anomaly check of every Agent in Organizations that turned detection on. The jobs
# worker runs it every 15 minutes as anomaly-checks.
run-anomaly-checks:
	api/.venv/bin/python -c "from api.domains.anomalies.checks import main; main()"

# One activity review of every Agent in Organizations that turned detection on. The jobs
# worker (make jobs-up) runs it every 15 minutes as activity-review.
run-activity-review:
	api/.venv/bin/python -c "from api.domains.anomalies.reviews import main; main()"

# Sets the Stripe account in STRIPE_SECRET_KEY up for Tier subscriptions from the Tier catalog:
# a monthly Price per paid Tier, and the customer portal. Safe to run again; ARGS=--dry-run
# shows what it would change. See docs/guidelines/operations.md#payments-stripe.
stripe-setup-tiers:
	cd api && uv run python -c "from api.domains.subscriptions.stripe_setup import main; main()" $(ARGS)

# The hourly product analytics message counts, first runs and activations, sent for the
# previous closed hour. Sends
# nothing unless ANALYTICS_ENABLED is true; point ANALYTICS_POSTHOG_HOST at a test receiver.
report-message-counts:
	cd api && uv run python -c "from api.domains.analytics.message_counts import main; main()"

# Operator-run, never scheduled: classifies stored shell Tool Calls into Business Actions
# against whatever DB_CONNECTION_URL points at. Safe to re-run; a re-run re-maps changed
# rows and removes rows the catalogue no longer produces, and never changes their status.
backfill-business-actions:
	cd api && uv run python -c "from api.domains.business_value.backfill import main; main()"

# Local-only: populate the dev database with realistic Event Deliveries for
# manually exercising the Platform Event Delivery Monitor UI. Safe to re-run.
seed-event-deliveries:
	api/.venv/bin/python -m api.scripts.seed_event_delivery_monitor_fixtures --count 200

# Local-only: populate the dev database with realistic cost records for manually
# exercising the org and platform Cost pages. Safe to re-run.
seed-costs:
	api/.venv/bin/python -m api.scripts.seed_cost_fixtures --count "$${SEED_COST_COUNT:-4000}"

# Local-only: give an Agent five days of history so anomaly checks judge it straight
# away. SEED_ARGS=--spike adds an unusual few minutes; SEED_ARGS=--clear undoes it.
seed-anomaly-history:
	api/.venv/bin/python -m api.scripts.seed_anomaly_history \
		--agent-id "$${SEED_AGENT_ID:?Set SEED_AGENT_ID}" $(SEED_ARGS)

# Local-only: create stopped Telegram Agents for manually exercising Agent-owned
# template override authoring. Set SEED_AGENT_ORGANIZATION_ID before invoking.
seed-agent-overrides:
	api/.venv/bin/python -m api.scripts.seed_agent_override_fixtures \
		--organization-id "$${SEED_AGENT_ORGANIZATION_ID:?Set SEED_AGENT_ORGANIZATION_ID}" \
		--count "$${SEED_AGENT_COUNT:-3}"

migrate:
	cd api && uv run python -m alembic upgrade head

merge-heads:
	@cd api && \
	head_output="$$(uv run alembic heads)" && \
	heads="$$(printf '%s\n' "$$head_output" | awk '$$2 == "(head)" { print $$1 }')" && \
	count="$$(printf '%s\n' "$$heads" | awk 'NF { count += 1 } END { print count + 0 }')" && \
	if [ "$$count" -eq 0 ]; then \
		echo "No Alembic heads found."; \
		exit 1; \
	elif [ "$$count" -eq 1 ]; then \
		echo "One Alembic head found ($$heads); nothing to merge."; \
	else \
		echo "Merging $$count Alembic heads: $$heads"; \
		uv run alembic merge -m "merge heads" $$heads; \
	fi

rollback:
	cd api && uv run python -m alembic downgrade -1

makemigrations:
	@cd api && read -p "Enter migration message: " message; \
	uv run python -m alembic revision --autogenerate -m "$$message"

# SHARD=K/N runs one slice of the suite (CI splits it across runners).
# WORKERS=N overrides the pytest-xdist defaults in api/tests/conftest.py.
WORKERS ?= auto
test-api:
	cd api && uv run python -m pytest tests --ignore=tests/integration/test_kubernetes_client.py -n $(WORKERS) --dist loadgroup -v $(if $(SHARD),--shard=$(SHARD))

test-api-k8s:
	cd api && uv run python -m pytest tests/integration/test_kubernetes_client.py -v

test-api-runtime:
	@case "$(RUNTIME)" in hermes|openclaw) ;; *) echo 'RUNTIME must be hermes or openclaw'; exit 1 ;; esac
	cd api && uv run python -m pytest runtime_tests/test_$(RUNTIME)_*.py -v

test-integration-isolation:
	@case "$(RUNTIME)" in hermes|openclaw|both) ;; *) echo 'RUNTIME must be hermes, openclaw or both'; exit 1 ;; esac
	@mkdir -p .scratch
	cd api && ISOLATION_TEST_RUNTIME=$(RUNTIME) uv run python -m pytest k8s_runtime_tests -v --junitxml=../.scratch/isolation-junit.xml

test-ui:
	cd web && bun run test

lint-ui:
	cd web && bun lint

fmt-ui:
	cd web && bun fmt

fmt-check-ui:
	cd web && bun fmt --check

check-ui:
	cd web && bun check

check-ui-image:
	docker build -t agentbarn-ui:smoke web
	web/nginx/smoke-test.sh agentbarn-ui:smoke

coverage:
	cd api && uv run python -m pytest tests -v --cov=api --cov-report=term-missing --cov-report=xml

check-api:
	cd api && uv run ruff check . && uv run ruff format --check . && uv run ty check .

check-migrations:
	@cd api && heads=$$(uv run python -m alembic heads); \
	count=$$(printf '%s\n' "$$heads" | grep -c .); \
	if [ "$$count" -ne 1 ]; then \
		echo "Expected exactly one alembic head, found $$count:"; \
		printf '%s\n' "$$heads"; \
		exit 1; \
	fi

check-monitoring:
	helm/monitoring/tests/run.sh

fix-api:
	cd api && uv run ruff check --fix && uv run ruff format .

# Docker commands
#
# The full app stack (db/redis/api/worker/communications/ui + k3d cluster) is run via
# ./run.sh and ./stop.sh at the repo root, not make targets — see README.
# The db/redis-only targets below remain for the native dev-* workflow.

db-up:
	$(COMPOSE) up -d db

db-down:
	$(COMPOSE) stop db

db-logs:
	$(COMPOSE) logs -f db

db-restart:
	$(COMPOSE) restart db

redis-up:
	$(COMPOSE) up -d redis

redis-down:
	$(COMPOSE) stop redis

redis-logs:
	$(COMPOSE) logs -f redis

# Bounded operator-only private file cleanup (requires configured artifact storage).
.PHONY: purge-artifacts
purge-artifacts:
	cd api && PYTHONPATH=.. uv run $(if $(wildcard .garage/application.env),--env-file ../.garage/application.env,) $(if $(wildcard .garage/provisioner-host.env),--env-file ../.garage/provisioner-host.env,) python -m api.domains.artifacts.maintenance

# Explicit real-image artifact contract (both image variables are required).
.PHONY: test-artifact-runtime
test-artifact-runtime:
	cd api && uv run python -m pytest runtime_tests/test_artifacts.py -v

.PHONY: check-artifacts
check-artifacts:
	cd api && uv run python scripts/check_artifact_charts.py

.PHONY: garage-up garage-down garage-status
# Generates private, ignored credentials once; reuses named volumes and keys on restart.
garage-up:
	cd api && uv run python scripts/provision_garage.py up

garage-down:
	cd api && uv run python scripts/provision_garage.py down

garage-status:
	cd api && uv run python scripts/provision_garage.py status

.PHONY: test-artifact-deployment
test-artifact-deployment:
	cd api && uv run python -m pytest runtime_tests/test_artifact_deployment.py -v

.PHONY: garage-backup
garage-backup:
	@test -n "$(BACKUP_DIR)" || (echo 'Set BACKUP_DIR to a new private directory'; exit 1)
	cd api && uv run python scripts/provision_garage.py backup --backup-dir "$(BACKUP_DIR)"

.PHONY: test-garage-cluster
# Creates and removes a fresh three-node local k3d cluster; never uses current kubeconfig.
test-garage-cluster:
	cd api && uv run python -m pytest runtime_tests/test_garage_cluster.py -v
