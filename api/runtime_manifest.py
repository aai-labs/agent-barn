"""Compile immutable runtime changes in the API image, or once for a source checkout."""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).parent
OUTPUT = ROOT / "runtime-manifest.json"
RUNTIMES = {"openclaw", "hermes"}


def compile_manifests(directory: Path) -> dict:
    manifests = {name: {} for name in sorted(RUNTIMES)}
    for path in sorted(directory.iterdir()):
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*\.json", path.name) or path.is_symlink():
            raise ValueError(f"Invalid runtime change filename: {path}")
        entry = json.loads(path.read_text())
        if set(entry) != {"runtimes", "category", "priority", "summary"}:
            raise ValueError(f"Expected runtimes, category, priority and summary in {path}")
        targets = entry.pop("runtimes")
        if (
            not isinstance(targets, list)
            or not targets
            or not set(targets) <= RUNTIMES
            or len(set(targets)) != len(targets)
        ):
            raise ValueError(f"Invalid runtime selection in {path}")
        if entry["priority"] not in {"required", "recommended", "passive"}:
            raise ValueError(f"Invalid priority in {path}")
        if entry["category"] not in {"feature", "fix", "performance", "security", "improvement"}:
            raise ValueError(f"Invalid category in {path}")
        if not isinstance(entry["summary"], str) or not 1 <= len(entry["summary"].strip()) <= 240:
            raise ValueError(f"Expected a short user-facing summary in {path}")
        for target in targets:
            manifests[target][path.stem] = entry
    return {
        name: {"fingerprint": hashlib.sha256(json.dumps(list(entries)).encode()).hexdigest(), "entries": entries}
        for name, entries in manifests.items()
    }


if __name__ == "__main__":
    OUTPUT.write_text(json.dumps(compile_manifests(ROOT / "runtime-changes")))
