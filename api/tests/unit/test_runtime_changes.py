import json
from unittest.mock import patch

import pytest

from api.check_runtime_changes import check
from api.domains.agents.runtime_versions import MANIFESTS, pending_changes, snapshot
from api.runtime_manifest import compile_manifests


def add(directory, name, runtimes, priority="recommended"):
    (directory / f"{name}.json").write_text(
        json.dumps({"runtimes": runtimes, "priority": priority, "category": "feature", "summary": name})
    )
    return {f"api/runtime-changes/{name}.json": "A"}


@pytest.mark.parametrize("first,second", [("a", "b"), ("b", "a")])
def test_concurrent_changes_survive_either_merge_order(tmp_path, first, second):
    add(tmp_path, first, ["hermes", "openclaw"])
    with patch.dict(MANIFESTS, compile_manifests(tmp_path)):
        applied = snapshot("hermes")
    add(tmp_path, second, ["hermes"], "required")
    add(tmp_path, "silent", ["hermes"], "passive")
    with patch.dict(MANIFESTS, compile_manifests(tmp_path)):
        assert [item["id"] for item in pending_changes("hermes", applied)] == [second]
        assert pending_changes("openclaw", applied) == []
        assert pending_changes("hermes", snapshot("hermes")) == []
        assert [item["id"] for item in pending_changes("hermes", {"ids": [], "fingerprint": ""})] == ["a", "b"]


def test_gate_requires_new_entries_covering_each_runtime(tmp_path):
    hermes = {"api/domains/agents/builders/hermes.py": "M"}
    both = {"api/domains/agents/scripts/file-sync.py": "D"}
    claw = {"api/domains/agents/scripts/openclaw/start.sh": "M"}
    check(tmp_path, hermes, "Renamed a local variable.")
    check(tmp_path, {"docs/INDEX.md": "M"}, "")
    new = add(tmp_path, "a", ["hermes"])
    check(tmp_path, hermes | new, "")
    for diff in [hermes, claw | new, both | new, both]:
        with pytest.raises(ValueError, match="Add a new"):
            check(tmp_path, diff, "")
    check(tmp_path, both | new | add(tmp_path, "b", ["openclaw"]), "")


@pytest.mark.parametrize("status", ["D", "M", "T"])
def test_gate_rejects_mutation_even_with_exemption(tmp_path, status):
    with pytest.raises(ValueError, match="append-only"):
        check(tmp_path, {"api/runtime-changes/a.json": status}, "Refactor")


@pytest.mark.parametrize("targets,priority", [([], "passive"), (["unknown"], "recommended"), (["hermes"], "other")])
def test_invalid_entry_fails_compilation(tmp_path, targets, priority):
    add(tmp_path, "bad", targets, priority)
    with pytest.raises(ValueError):
        compile_manifests(tmp_path)
