"""Render the API chart and check the restore point deploy wiring and the jobs worker.

Every periodic job runs in the jobs worker, so no CronJob may come back, and the worker
must be told to run every job and carry the restore point settings. Agent and restore
point volumes take their own storage class, so they can move to sized storage while the
platform's volumes stay where they are. Each job's schedule and time limit are checked
with the registry, in api/tests/unit/test_jobs_app.py.
"""

import subprocess
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "helm/agentbarn-api"
HELMFILE = ROOT / "helmfile.yaml.gotmpl"
# Unset, Agents keep the platform's class: an existing deploy sees no change.
AGENT_STORAGE_CLASS_VALUE = '{{ env "AGENT_STORAGE_CLASS" | default (env "STORAGE_CLASS") | quote }}'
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
            # Switch the optional jobs on too.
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


def main() -> None:
    check_deploy_passthrough()
    check_agent_storage_class()
    documents = render()
    assert not [d["metadata"]["name"] for d in documents if d["kind"] == "CronJob"], "the chart renders a CronJob"
    worker = next(d for d in documents if d["metadata"]["name"] == "restore-points-test-jobs")
    assert worker["spec"]["strategy"]["type"] == "Recreate" and worker["spec"]["replicas"] == 1
    container = worker["spec"]["template"]["spec"]["containers"][0]
    env = {entry["name"]: entry.get("value") for entry in container["env"]}
    switches = (CHART / "templates/_helpers.tpl").read_text()
    switches = switches[switches.index('define "agentbarn-api.jobSwitches"') :]
    switches = switches[: switches.index("{{- end }}")].splitlines()[1:]
    assert env["JOBS_ENABLED"].split(",") == sorted(line.split(":", 1)[0] for line in switches if line.strip())
    for name in (
        "RESTORE_POINT_SIZE",
        "RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES",
        "RESTORE_POINT_SCHEDULE_MAX_CONCURRENT",
    ):
        assert name in env, f"the jobs worker has no {name}"
    print("API jobs worker chart checks passed")


if __name__ == "__main__":
    main()
