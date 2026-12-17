#!/usr/bin/env bash
# Stop the local dev stack started by ./run.sh.
#
# Usage:
#   ./stop.sh          stop containers; DB/redis data and the k3d cluster survive
#   ./stop.sh --clean  also delete the k3d cluster (agent base images will need
#                       reloading on the next ./run.sh). Volumes are never
#                       touched — DB/redis data always survives.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$REPO_ROOT"

CLEAN=false
for arg in "$@"; do
  case "$arg" in
    --clean) CLEAN=true ;;
    *) echo "Unknown option: $arg (usage: ./stop.sh [--clean])" >&2; exit 1 ;;
  esac
done

green()  { printf '\033[32m%s\033[0m\n' "$*"; }
step()   { printf '\n\033[1m▶ %s\033[0m\n' "$*"; }

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

COMPOSE="docker compose -f compose.yml"
# down only touches services whose profile is active; list every profile in compose.yml
# so the k3d background jobs, LiteLLM and local Hindsight stop too.
COMPOSE_ALL="${COMPOSE} --profile k3d --profile local-hindsight --profile hatchet"
CLUSTER="${K3D_CLUSTER:-agentfarm-dev}"

# Also handles a pre-adoption standalone store and refreshes older private config.
# The helper stops only Garage, even when it belongs to the main project.
if [[ -f .garage/state.json ]]; then
  step "Stopping Garage (data and keys preserved)"
  (cd api && uv run python scripts/provision_garage.py down)
  unset GARAGE_SAVED_STATE_DIR GARAGE_SAVED_S3_PORT GARAGE_SAVED_VOLUME_PREFIX
fi

if [[ "$CLEAN" == true ]]; then
  step "Stopping and removing containers (volumes preserved)"
  ${COMPOSE_ALL} down --remove-orphans

  step "Deleting k3d cluster '${CLUSTER}'"
  # The Garage S3 forwarder sits on the cluster network, which can't be removed while it does.
  docker rm -f "k3d-${CLUSTER}-garage-s3" >/dev/null 2>&1 || true
  ${COMPOSE} --profile k3d run --rm k3d-runner k3d cluster delete "${CLUSTER}" || true
  rm -rf .k3d

  green "Clean stop complete (DB/redis volumes preserved) — next ./run.sh rebuilds the cluster and reloads images from scratch."
else
  step "Stopping containers (data and k3d cluster preserved)"
  ${COMPOSE_ALL} down

  step "Stopping k3d cluster '${CLUSTER}'"
  docker stop "k3d-${CLUSTER}-garage-s3" >/dev/null 2>&1 || true
  ${COMPOSE} --profile k3d run --rm k3d-runner k3d cluster stop "${CLUSTER}" 2>/dev/null || true

  green "Stopped. Resume with ./run.sh"
fi
