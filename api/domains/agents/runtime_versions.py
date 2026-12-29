"""Compare the running snapshot with the manifest shipped in this API build."""

import json

from api.runtime_manifest import OUTPUT, ROOT, compile_manifests

MANIFESTS = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else compile_manifests(ROOT / "runtime-changes")


def snapshot(runtime: str) -> dict:
    manifest = MANIFESTS[runtime]
    return {"fingerprint": manifest["fingerprint"], "ids": list(manifest["entries"])}


def pending_changes(runtime: str, running: dict | None) -> list[dict]:
    manifest = MANIFESTS[runtime]
    if running is None or running["fingerprint"] == manifest["fingerprint"]:
        return []
    applied = set(running["ids"])
    return [
        {"id": key, **entry}
        for key, entry in manifest["entries"].items()
        if key not in applied and entry["priority"] != "passive"
    ]
