#!/usr/bin/env bash
# Checks every line of alertmanager_routes.txt against the rendered
# Alertmanager config (generated/alertmanager.yml, from run.sh).
# Usage: alertmanager_routes_test.sh <alertmanager image>
set -euo pipefail

IMAGE=$1
DIR="$(cd "$(dirname "$0")" && pwd)"
failed=0
checked=0

while IFS= read -r line; do
  [[ -z "${line// }" || "$line" == \#* ]] && continue
  expected="${line%% | *}"
  labels="${line#* | }"
  # shellcheck disable=SC2086 # labels are space-separated amtool arguments
  tree=$(docker run --rm -v "$DIR:/tests:ro" --entrypoint amtool "$IMAGE" \
    config routes test --config.file=/tests/generated/alertmanager.yml --tree $labels)
  # The deepest route is the last tree line ("└── <route>  receiver: <name>").
  got=$(printf '%s\n' "$tree" | grep -- '└── ' | tail -1 | sed -E 's/^[[:space:]│]*└── //; s/[[:space:]]+receiver: .*$//')
  checked=$((checked + 1))
  if [[ "$got" != "$expected" ]]; then
    echo "FAIL: $labels"
    echo "  expected route: $expected"
    echo "  got route:      $got"
    failed=1
  fi
done < "$DIR/alertmanager_routes.txt"

if [[ $failed -ne 0 ]]; then
  exit 1
fi
echo "alertmanager routes: $checked checked"
