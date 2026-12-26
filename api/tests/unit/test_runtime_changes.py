import json
import subprocess
from unittest.mock import patch

import pytest

from api import check_runtime_changes as gate
from api.check_runtime_changes import Unit, check, first_parent_units, trailer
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


SERVICE = {"api/domains/agents/service.py": "M"}
HERMES = {"api/domains/agents/builders/hermes.py": "M"}


def test_promotion_passes_when_each_merged_change_passed_alone(tmp_path):
    new = add(tmp_path, "a", ["hermes"])
    exempt = Unit("#1", SERVICE, "Only a message changes.")
    covered = Unit("#2", HERMES | new, "")
    check(tmp_path, SERVICE | HERMES | new, "", [exempt, covered, Unit("#3", {"docs/INDEX.md": "M"}, "")])


def test_promotion_fails_naming_each_change_without_coverage_or_exemption(tmp_path):
    with pytest.raises(ValueError, match=r"Add a new .*Not covered or exempt: #2\."):
        check(tmp_path, SERVICE | HERMES, "", [Unit("#1", SERVICE, "Only a message changes."), Unit("#2", HERMES, "")])


def test_an_exemption_does_not_cover_a_change_that_also_adds_entries(tmp_path):
    new = add(tmp_path, "a", ["hermes"])
    with pytest.raises(ValueError, match="#1"):
        check(tmp_path, SERVICE | new, "", [Unit("#1", SERVICE | new, "Mixed.")])


def test_entries_anywhere_in_the_range_cover_each_change(tmp_path):
    new = add(tmp_path, "a", ["hermes", "openclaw"])
    check(
        tmp_path,
        SERVICE | new,
        "Head trailer is ignored when entries exist.",
        [Unit("#1", SERVICE, ""), Unit("#2", new, "")],
    )


@pytest.mark.parametrize("status", ["D", "M"])
def test_a_promotion_cannot_hide_a_mutated_entry(tmp_path, status):
    with pytest.raises(ValueError, match="append-only"):
        check(tmp_path, {"api/runtime-changes/a.json": status}, "", [Unit("#1", {}, "Refactor")])


def run(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def commit(repo, path, message):
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(target.read_text() + "x\n" if target.exists() else "x\n")
    run(repo, "add", path)
    run(repo, "commit", "-q", "-m", message)


def merge(repo, branch, path, *messages):
    run(repo, "switch", "-q", "-c", branch, "staging")
    for message in messages:
        commit(repo, path, message)
    run(repo, "switch", "-q", "staging")
    run(repo, "merge", "-q", "--no-ff", "-m", f"Merge {branch}", branch)


@pytest.fixture
def repo(tmp_path):
    run(tmp_path, "init", "-q", "-b", "main")
    run(tmp_path, "config", "user.email", "ci@example.com")
    run(tmp_path, "config", "user.name", "CI")
    commit(tmp_path, "README.md", "Start")
    run(tmp_path, "branch", "staging")
    run(tmp_path, "switch", "-q", "staging")
    return tmp_path


def test_merged_changes_keep_the_exemption_on_their_own_pull_request_head(repo, tmp_path_factory):
    entries = tmp_path_factory.mktemp("entries")
    # Like #593: the change itself has no trailer; a later head commit carries it.
    merge(repo, "bot-copy", "api/domains/agents/service.py", "Change copy", "Docs\n\nRuntime-Unchanged: Only copy.")
    merge(repo, "deps", "api/uv.lock", "Bump deps")
    run(
        repo, "commit", "-q", "--allow-empty", "-m", "Squashed\n\n* Edit\n\nRuntime-Unchanged: Squashed copy.\n\n* Tidy"
    )
    units = first_parent_units("main", "staging", repo)
    assert [(unit.label.split(" ", 1)[1], unit.reason) for unit in units] == [
        ("Squashed", "Squashed copy."),
        ("Merge deps", ""),
        ("Merge bot-copy", "Only copy."),
    ]
    assert list(units[2].changes) == list(SERVICE)
    # The promotion head is the squash, whose exemption is not a trailer: only the units pass it.
    assert trailer("staging", repo) == ""
    check(entries, gate.diff("main", "staging", repo), trailer("staging", repo), units)

    merge(repo, "hermes", "api/domains/agents/builders/hermes.py", "Change startup")
    with pytest.raises(ValueError, match="Merge hermes"):
        check(
            entries,
            gate.diff("main", "staging", repo),
            trailer("staging", repo),
            first_parent_units("main", "staging", repo),
        )
