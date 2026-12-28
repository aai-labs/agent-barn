#!/bin/sh
# Boots the gateway on /in/openclaw.json, sends it one chat message with an image, and
# writes the request its model got to /out/request.json.
set -e
mkdir -p "$HOME/.openclaw/workspace"
cp /in/openclaw.json "$HOME/.openclaw/openclaw.json"
node /in/check.mjs &
check=$!
openclaw gateway --allow-unconfigured > /out/gateway.log 2>&1 &
wait "$check"
