#!/usr/bin/env bash
# Monitoring chart checks: promtool unit tests for the alert rules and a
# PromQL parse check for every dashboard panel expr. Requires helm, docker,
# and the chart dependency built (helm dependency build helm/monitoring).
set -euo pipefail

cd "$(dirname "$0")/../../.."
GEN=helm/monitoring/tests/generated
mkdir -p "$GEN"

PROMTOOL_IMAGE="${PROMTOOL_IMAGE:-prom/prometheus:v3.5.0}"
# The Alertmanager the pinned prometheus subchart ships (Chart.lock); bump it
# with the chart.
AMTOOL_IMAGE="${AMTOOL_IMAGE:-quay.io/prometheus/alertmanager:v0.33.1}"

# --no-project --with pyyaml: the extractor only needs PyYAML, so don't
# force a full api dependency sync (matters on fresh CI runners).
# The alert rules live in the Prometheus server ConfigMap
# (serverFiles."alerting_rules.yml"); extract.py pulls them back out of the
# full render.
# The chart requires webAuth values (helmfile derives them per deploy); use
# the test fixture that mirrors them.
helm template helm/monitoring -f helm/monitoring/tests/web-auth-values.yaml \
  > "$GEN/render.yaml"
uv run --no-project --with pyyaml python helm/monitoring/tests/extract.py rules \
  < "$GEN/render.yaml" > "$GEN/rules.yaml"
uv run --no-project --with pyyaml python helm/monitoring/tests/extract.py alertmanager \
  < "$GEN/render.yaml" > "$GEN/alertmanager.yml"

uv run --no-project --with pyyaml python helm/monitoring/tests/extract.py dashboards helm/monitoring/dashboards \
  > "$GEN/dashboard-rules.yaml"

docker run --rm -v "$PWD/helm/monitoring/tests:/tests:ro" \
  --entrypoint promtool "$PROMTOOL_IMAGE" \
  check rules /tests/generated/dashboard-rules.yaml

docker run --rm -v "$PWD/helm/monitoring/tests:/tests:ro" \
  --entrypoint promtool "$PROMTOOL_IMAGE" \
  test rules /tests/alerts_test.yaml

# Alertmanager: the rendered config loads, and each alert in
# alertmanager_routes.txt reaches the route it names (which sets its repeat).
docker run --rm -v "$PWD/helm/monitoring/tests:/tests:ro" \
  --entrypoint amtool "$AMTOOL_IMAGE" \
  check-config /tests/generated/alertmanager.yml
helm/monitoring/tests/alertmanager_routes_test.sh "$AMTOOL_IMAGE"

# Web auth wiring (Prometheus/Alertmanager basic auth and every client).
uv run --no-project --with pyyaml --with bcrypt python helm/monitoring/tests/web_auth_test.py helm/monitoring

# The hook Job's SA grants on clusters where k8s/agent-farm-user*.yaml is all
# it gets.
uv run --no-project --with pyyaml python helm/monitoring/tests/sa_permissions_test.py .

# The volume-stats sidecar's script, and every platform volume wired to it
# (postgres, Prometheus, Alertmanager) or, for Garage, reachable on its own
# metrics (AF-544).
uv run --no-project python helm/monitoring/tests/volume_stats_test.py .
uv run --no-project --with pyyaml python helm/monitoring/tests/volume_stats_render_test.py .

echo "monitoring checks passed"
