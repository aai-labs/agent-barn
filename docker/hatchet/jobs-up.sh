#!/usr/bin/env bash
# Starts the job engine (Hatchet) and the jobs worker beside a stack ./run.sh already
# started, and hands the periodic jobs over to them. Safe to run again.
#
# See docs/guidelines/operations.md#job-engine.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

green()  { printf '\033[32m%s\033[0m\n' "$*"; }
red()    { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }
step()   { printf '\n\033[1m▶ %s\033[0m\n' "$*"; }

[[ -f .env ]] || red ".env not found — run ./run.sh first"
set -a
# shellcheck disable=SC1091
source .env
set +a

COMPOSE=(docker compose -f compose.yml --profile hatchet)
# Hatchet seeds this tenant on first start (its documented DEFAULT_TENANT_ID).
TENANT_ID="707d0855-80ab-4e1f-a156-f1c4546cbf52"
# The Compose services that run the same jobs on a sleep loop. A job must run in one place.
LOOP_SERVICES=(workflow-maintenance cost-sync anomaly-checks activity-review tier-sweep agent-autostop
  restore-point-scheduler restore-point-reconciler budget-snapshots artifact-purge)

step "Creating the engine's database"
"${COMPOSE[@]}" up -d --wait db >/dev/null
if "${COMPOSE[@]}" exec -T db psql -U "$POSTGRES_USER" -d postgres -tAc \
    "select 1 from pg_database where datname = 'hatchet'" | grep -q 1; then
  green "  already exists"
else
  "${COMPOSE[@]}" exec -T db createdb -U "$POSTGRES_USER" hatchet
  green "  created"
fi

step "Starting the engine"
"${COMPOSE[@]}" up -d hatchet-lite >/dev/null
for _ in $(seq 1 60); do
  curl -fsS -o /dev/null "http://127.0.0.1:${HATCHET_PORT:-8888}/api/ready" 2>/dev/null && ready=1 && break
  sleep 2
done
[[ "${ready:-}" == 1 ]] || red "The engine did not become ready; see: docker compose --profile hatchet logs hatchet-lite"
green "  ready"

step "Worker token"
if [[ -n "${HATCHET_CLIENT_TOKEN:-}" ]]; then
  green "  HATCHET_CLIENT_TOKEN already set in .env"
else
  token="$("${COMPOSE[@]}" exec -T hatchet-lite /hatchet-admin token create \
    --config /config --tenant-id "$TENANT_ID" --name jobs --expiresIn 8760h 2>/dev/null | tail -1 | tr -d '[:space:]')"
  [[ -n "$token" ]] || red "Could not mint a worker token"
  # Replace the empty line .env.spec seeds rather than adding a second one.
  kept="$(grep -v '^HATCHET_CLIENT_TOKEN=' .env || true)"
  printf '%s\nHATCHET_CLIENT_TOKEN=%s\n' "$kept" "$token" > .env
  export HATCHET_CLIENT_TOKEN="$token"
  green "  minted and saved to .env (valid for one year)"
fi

step "Handing the jobs over"
"${COMPOSE[@]}" stop "${LOOP_SERVICES[@]}" >/dev/null 2>&1 || true
"${COMPOSE[@]}" up -d --build --no-deps jobs >/dev/null
green "  loop services stopped; jobs worker started"

printf '\n'
echo "Dashboard -> http://localhost:${HATCHET_PORT:-8888}  (admin@example.com / HATCHET_ADMIN_PASSWORD, default Admin123!!)"
echo "The next ./run.sh starts the loop services again; run 'make jobs-up' after it."
