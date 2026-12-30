#!/bin/sh
# Boots the gateway on /in/openclaw.json with Agent Barn's notices plugin, and has a scripted
# model use file tools that change nothing. Writes each reply and its model calls to /out/turns.json.
set -e
mkdir -p "$HOME/.openclaw/workspace" "$HOME/.openclaw/local-plugins"
cp -r /in/agentbarn-notices "$HOME/.openclaw/local-plugins/"
cp /in/openclaw.json "$HOME/.openclaw/openclaw.json"
printf 'one, two' > "$HOME/.openclaw/workspace/list.txt"
node /in/check.mjs &
check=$!
openclaw gateway --allow-unconfigured > /out/gateway.log 2>&1 &
wait "$check"
