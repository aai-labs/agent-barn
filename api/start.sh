#!/bin/sh
uvicorn api.ingest_main:app --host 0.0.0.0 --port 8001 &
# The product API process also serves the internal memory settings listener on this
# port, only when MEMORY_RUNTIME_SERVICE_KEY is set (api/memory_runtime_app.py).
export MEMORY_RUNTIME_PORT=8004
exec fastapi run api/main.py --port 8000
