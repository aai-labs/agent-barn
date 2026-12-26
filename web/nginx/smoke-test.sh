#!/usr/bin/env bash
# Smoke-tests the built web image's nginx: the app shell and its headers, and the Share
# Link proxy against a stand-in API (smoke-api.ts). Usage: smoke-test.sh IMAGE
# Needs Docker, curl and jq. Run by `make check-ui-image` and the UI workflow's Build job.
set -euo pipefail

image=${1:?usage: smoke-test.sh IMAGE}
here=$(cd "$(dirname "$0")" && pwd)
run=ui-smoke-$$
token=smoke-token-1234
# The stand-in API runs on Bun: the image's own build base unless SMOKE_API_IMAGE names
# another Bun image (one already pulled, say, on a machine that can't reach Docker Hub).
bun_image=${SMOKE_API_IMAGE:-$(sed -n 's/^FROM \(oven\/bun:[^ ]*\) AS base$/\1/p' "$here/../Dockerfile")}
: "${bun_image:?could not read the Bun base image from web/Dockerfile; set SMOKE_API_IMAGE}"
failures=0

# On any failure, nginx's own log says why (a config error stops it before any check).
cleanup() {
  local code=$?
  if [ "$code" -ne 0 ]; then
    echo "nginx log:"
    docker logs "$run-web" 2>&1 | tail -n 20 || true
  fi
  docker rm -f "$run-web" "$run-api" >/dev/null 2>&1 || true
  docker network rm "$run" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker network create "$run" >/dev/null
# The image resolves the API by name through the network's DNS, as in the cluster.
docker run -d --name "$run-api" --network "$run" --network-alias api \
  -v "$here/smoke-api.ts:/smoke-api.ts:ro" "$bun_image" bun /smoke-api.ts >/dev/null
docker run -d --name "$run-web" --network "$run" -p 127.0.0.1::3000 \
  -e BACKEND_URL=http://api:8000 "$image" >/dev/null
web="http://$(docker port "$run-web" 3000/tcp | head -n1)"
api() { docker exec "$run-web" wget -qO- "http://api:8000$1"; }

ready=false
for _ in $(seq 1 50); do
  if curl -fs -o /dev/null "$web/login" && api /__last >/dev/null 2>&1; then
    ready=true
    break
  fi
  sleep 0.2
done
if [ "$ready" != true ]; then
  echo "FAIL nginx or the stand-in API did not come up within 10 seconds"
  exit 1
fi

check() {
  if [ "$2" = "$3" ]; then
    echo "ok   $1"
  else
    echo "FAIL $1: expected [$3], got [$2]"
    failures=$((failures + 1))
  fi
}
status() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
header() { curl -s -o /dev/null -D - "${@:2}" | tr -d '\r' | awk -v name="$1" 'tolower($0) ~ "^"tolower(name)":" { sub(/^[^:]*: /, ""); print; exit }'; }
title() { curl -s "$@" | sed -n 's:.*<title>\(.*\)</title>.*:\1:p' | head -n1; }

check "/login is served" "$(status "$web/login")" 200
check "/login gets the app shell" "$(title "$web/login")" "Agent Barn"
check "/login refuses framing" "$(header Content-Security-Policy "$web/login")" "frame-ancestors 'none'"
check "/login/ refuses framing" "$(header Content-Security-Policy "$web/login/")" "frame-ancestors 'none'"
check "a deep link gets the app shell" "$(title "$web/dashboard/some-org/agents/some-agent")" "Agent Barn"
check "a deep link is answered 200" "$(status "$web/dashboard/some-org/agents/some-agent")" 200
check "nginx does not name its version" "$(header Server "$web/login")" "nginx"

# A failed request leaves these empty, and the checks after them say so.
seen=$(curl -s -X GET "$web/s/$token" -H 'Cookie: session=reader' -H 'Authorization: Bearer reader' \
  -H 'Content-Type: text/plain' --data-binary 'a body the reader sent') || true
check "a Share Link is asked of the API as a GET" "$(jq -r .method <<<"$seen")" GET
check "a Share Link goes to its page on the API" "$(jq -r .path <<<"$seen")" "/api/v1/public/shared-transcripts/$token/page"
check "the reader's Cookie stays behind" "$(jq -r .cookie <<<"$seen")" null
check "the reader's Authorization stays behind" "$(jq -r .authorization <<<"$seen")" null
check "the reader's body stays behind" "$(jq -r .body <<<"$seen")" null
# Status and Set-Cookie from the same response, so a missing cookie means a page came back
# without one rather than no page at all.
answer=$(curl -s -o /dev/null -D - "$web/s/$token" | tr -d '\r') || true
check "a Share Link is answered 200" "$(head -n1 <<<"$answer" | cut -d' ' -f2)" 200
check "the API's Set-Cookie is not passed on" "$(grep -i '^set-cookie:' <<<"$answer" || true)" ""

before=$(api /__last | jq .count) || true
check "a HEAD on a Share Link is answered 200" "$(status -I "$web/s/$token")" 200
check "a HEAD on a Share Link reaches the API" "$(api /__last | jq .count)" "$((before + 1))"
check "a HEAD on a Share Link is asked of the API as a GET" "$(api /__last | jq -r .last.method)" GET

before=$(api /__last | jq .count) || true
check "a POST to a Share Link is refused" "$(status -X POST --data x "$web/s/$token")" 403
check "the refused POST never reaches the API" "$(api /__last | jq .count)" "$before"

check "an API failure on a Share Link is a 503" "$(status "$web/s/upstream-fails")" 503
check "an API failure shows the unavailable page" "$(title "$web/s/upstream-fails")" "Unavailable · Agent Barn"

if [ "$failures" -gt 0 ]; then
  echo "$failures check(s) failed"
  exit 1
fi
echo "all checks passed"
