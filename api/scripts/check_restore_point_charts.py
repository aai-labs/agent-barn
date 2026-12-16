"""Render the API chart's CronJobs and check their deploy wiring, schedules and resources.

A stuck restore point run must not stall the next ones, and the CronJobs together must
not start enough pods at once to spike the namespace's CPU limit quota. Agent and restore
point volumes take their own storage class, so they can move to sized storage while the
platform's volumes stay where they are.
"""

import importlib.util
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONSTANTS = ROOT / "api/domains/restore_points/constants.py"
CHART = ROOT / "helm/agentbarn-api"
HELMFILE = ROOT / "helmfile.yaml.gotmpl"
# Unset, Agents keep the platform's class: an existing deploy sees no change.
AGENT_STORAGE_CLASS_VALUE = '{{ env "AGENT_STORAGE_CLASS" | default (env "STORAGE_CLASS") | quote }}'
# workflow-maintenance and agent-health-check run every minute, so this allows two more on any one minute.
MAX_CRONJOBS_PER_MINUTE = 4
RESTORE_POINT_VARIABLES = (
    "RESTORE_POINT_SIZE",
    "RESTORE_POINT_MAX_PER_AGENT",
    "RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES",
    "RESTORE_POINT_SCHEDULED_MAX_PER_AGENT",
    "RESTORE_POINT_SCHEDULE_MAX_CONCURRENT",
    "AGENT_STORAGE_CLASS",
)
# Each deploy reads its own environment's GitHub Variables. An unset variable
# arrives empty and Helmfile's default applies, so none of them is required.
DEPLOY_WORKFLOWS = {
    ".github/workflows/deploy.yml": "${{{{ vars[format('{{0}}{name}', github.ref_name == 'staging' && 'STAGING_' || '')] }}}}",
    ".github/workflows/deploy-public.yml": "${{{{ vars.PUBLIC_{name} }}}}",
}


def render() -> list[dict[str, Any]]:
    result = subprocess.run(
        [
            "helm",
            "template",
            "restore-points-test",
            str(CHART),
            "--set",
            "dbConnectionUrl=postgresql://test:test@postgres/test",
            "--set",
            "secretSigningKey=test",
            "--set",
            "platformAdminCredentials=test@example.com:Test1234",
            "--set",
            "agentTokenEncryptionKey=test",
            "--set",
            "environment=test",
            "--set",
            "webAppUrl=http://ui.test",
            "--set",
            "ingestBaseUrl=http://ingest.test",
            "--set",
            "organizationLlmBudgets.defaultOrganizationUsd=100",
            "--set",
            "organizationLlmBudgets.defaultAgentUsd=25",
            "--set",
            "registry.server=registry.test",
            "--set",
            "registry.username=test",
            "--set",
            "registry.password=test",
            "--set",
            "kubeconfigB64=Zml4dHVyZQ==",
            # Render the optional CronJobs too.
            "--set",
            "memory.enabled=true",
            "--set",
            "memory.litellmKeyHashes=test",
            "--set",
            "analyticsEnabled=true",
            "--set",
            "artifacts.purgeEnabled=true",
            "--set",
            "artifacts.existingSecret=test",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr)
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def interval_seconds(schedule: str) -> int:
    match = re.fullmatch(r"(?:\*|\d+-59)/(\d+) \* \* \* \*", schedule)
    assert match, f"expected an every-N-minutes schedule, got {schedule!r}"
    return int(match.group(1)) * 60


def reconciliation_max_runtime_seconds() -> int:
    spec = importlib.util.spec_from_file_location("restore_point_constants", CONSTANTS)
    assert spec and spec.loader
    constants = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(constants)
    return constants.RESTORE_POINT_RECONCILIATION_MAX_RUNTIME_SECONDS


def helmfile_sync_env(workflow: str) -> dict[str, str]:
    document = yaml.safe_load((ROOT / workflow).read_text())
    for job in document["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == "Helmfile sync":
                return step.get("env", {})
    raise AssertionError(f"{workflow} has no Helmfile sync step")


def check_deploy_passthrough() -> None:
    for workflow, expected in DEPLOY_WORKFLOWS.items():
        env = helmfile_sync_env(workflow)
        for name in RESTORE_POINT_VARIABLES:
            assert env.get(name) == expected.format(name=name), f"{workflow} does not pass {name} through"


def check_agent_storage_class() -> None:
    lines = HELMFILE.read_text().splitlines()
    release = lines.index("  - name: agentbarn-api")
    end = next((i for i in range(release + 1, len(lines)) if lines[i].startswith("  - name: ")), len(lines))
    entry = lines.index("      - name: storageClass", release, end)
    assert lines[entry + 1].strip() == f"value: {AGENT_STORAGE_CLASS_VALUE}", (
        "agentbarn-api must take AGENT_STORAGE_CLASS, falling back to STORAGE_CLASS"
    )


def start_minutes(schedule: str) -> set[int]:
    minute, hour, *rest = schedule.split()
    # A daily CronJob fixes its hour too; it is counted on its minute in every hour, which
    # can only overstate the load on that minute.
    assert (hour == "*" or hour.isdigit()) and rest == ["*"] * 3, (
        f"expected a schedule that only varies by minute, or by minute at a fixed hour, got {schedule!r}"
    )
    match = re.fullmatch(r"(\*|\d+)(?:-(\d+))?(?:/(\d+))?", minute)
    assert match, f"unsupported minute field in {schedule!r}"
    start, end, step = match.groups()
    first = 0 if start == "*" else int(start)
    # A bare start with a step ("5/10") runs to the end of the hour, as in cron.
    last = 59 if start == "*" or (step and not end) else int(end or start)
    return set(range(first, last + 1, int(step or 1)))


def check_cronjob_load(cronjobs: dict[str, dict[str, Any]]) -> None:
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    for name, cronjob in cronjobs.items():
        for container in cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]:
            assert container["resources"] == values["jobs"]["resources"], f"{name} does not use jobs.resources"
    starts = {name: start_minutes(cronjob["spec"]["schedule"]) for name, cronjob in cronjobs.items()}
    for minute in range(60):
        starting = sorted(name for name, minutes in starts.items() if minute in minutes)
        assert len(starting) <= MAX_CRONJOBS_PER_MINUTE, f"minute {minute} starts {len(starting)} CronJobs: {starting}"


def main() -> None:
    check_deploy_passthrough()
    check_agent_storage_class()
    cronjobs = {document["metadata"]["name"]: document for document in render() if document["kind"] == "CronJob"}
    assert len(cronjobs) == 17, f"expected all 17 CronJobs to render, got {sorted(cronjobs)}"
    check_cronjob_load(cronjobs)
    for name in ("restore-points-test-restore-point-schedule", "restore-points-test-restore-point-reconciliation"):
        spec = cronjobs[name]["spec"]
        # Forbid alone lets one run that never finishes (a Pending pod, a hung call) skip
        # every later one, so each run must also end inside its own window.
        assert spec["concurrencyPolicy"] == "Forbid", name
        deadline = spec["jobTemplate"]["spec"].get("activeDeadlineSeconds")
        assert isinstance(deadline, int) and deadline > 0, f"{name} has no activeDeadlineSeconds"
        assert deadline < interval_seconds(spec["schedule"]), f"{name} can outlive its schedule window"
    reconciliation = cronjobs["restore-points-test-restore-point-reconciliation"]["spec"]["jobTemplate"]["spec"]
    assert reconciliation["activeDeadlineSeconds"] > reconciliation_max_runtime_seconds(), (
        "the reconciliation deadline must leave room for the run's own time budget"
    )
    print("API CronJob chart checks passed")


if __name__ == "__main__":
    main()
