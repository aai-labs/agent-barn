#!/bin/sh
# Restarts the Internal API whenever it exits: the pod's probes check only the product API.
# It isn't a container of its own because the pod would be unready while that one restarted,
# which would take the product API offline too.
while true; do
  uvicorn api.internal_main:app --host 0.0.0.0 --port 8001
  echo "The Internal API exited with status $?; restarting it" >&2
  sleep 2
done &
exec fastapi run api/main.py --port 8000
