"""Render the API chart and check the restore point deploy wiring and the jobs worker.

Every periodic job runs in the jobs worker, so no CronJob may come back, and the worker
must be told to run every job and carry the restore point settings. Agent and restore
point volumes take their own storage class, so they can move to sized storage while the
platform's volumes stay where they are. Each job's schedule and time limit are checked
with the registry, in api/tests/unit/test_jobs_app.py. Garage's data size reaches both the
Garage bootstrap and Helmfile, so the two never disagree about the volume template.
"""

import subprocess
import tempfile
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
    "RESTORE_POINT_STORAGE",
    "RESTORE_POINT_MAX_BYTES_PER_AGENT",
    "RESTORE_POINT_GARAGE_MIN_FREE_BYTES",
    "RESTORE_POINT_S3_JOB_ENDPOINT_URL",
    "RESTORE_POINT_TRANSFER_ENABLED",
    "RESTORE_POINT_TRANSFER_MAX_CONCURRENT",
    "RESTORE_POINT_TRANSFER_MAX_ATTEMPTS",
    "RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS",
    "AGENT_STORAGE_CLASS",
    "GARAGE_DATA_SIZE",
)
# Each deploy reads its own environment's GitHub Variables. An unset variable
# arrives empty and Helmfile's default applies, so none of them is required.
DEPLOY_WORKFLOWS = {
    ".github/workflows/deploy.yml": "${{{{ vars[format('{{0}}{name}', github.ref_name == 'staging' && 'STAGING_' || '')] }}}}",
    ".github/workflows/deploy-public.yml": "${{{{ vars.PUBLIC_{name} }}}}",
}


def render(*extra: str) -> list[dict[str, Any]]:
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
            *extra,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr)
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def workflow_step(workflow: str, name: str) -> dict[str, Any]:
    document = yaml.safe_load((ROOT / workflow).read_text())
    for job in document["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == name:
                return step
    raise AssertionError(f"{workflow} has no {name} step")


def check_deploy_passthrough() -> None:
    for workflow, expected in DEPLOY_WORKFLOWS.items():
        env = workflow_step(workflow, "Helmfile sync").get("env", {})
        for name in RESTORE_POINT_VARIABLES:
            assert env.get(name) == expected.format(name=name), f"{workflow} does not pass {name} through"
        # Garage's bootstrap installs the chart before Helmfile does. Both must ask for the
        # same data size, since Kubernetes refuses to change a StatefulSet's volume template.
        bootstrap = workflow_step(workflow, "Bootstrap private Garage")
        assert bootstrap.get("env", {}).get("GARAGE_DATA_SIZE") == expected.format(name="GARAGE_DATA_SIZE"), (
            f"{workflow} does not pass GARAGE_DATA_SIZE to the Garage bootstrap"
        )
        assert '--data-size "$GARAGE_DATA_SIZE"' in bootstrap["run"], f"{workflow} bootstrap ignores GARAGE_DATA_SIZE"


def check_agent_storage_class() -> None:
    lines = HELMFILE.read_text().splitlines()
    release = lines.index("  - name: agentbarn-api")
    end = next((i for i in range(release + 1, len(lines)) if lines[i].startswith("  - name: ")), len(lines))
    entry = lines.index("      - name: storageClass", release, end)
    assert lines[entry + 1].strip() == f"value: {AGENT_STORAGE_CLASS_VALUE}", (
        "agentbarn-api must take AGENT_STORAGE_CLASS, falling back to STORAGE_CLASS"
    )


def check_byte_counts() -> None:
    """A byte count in a values file reaches the API as a whole number, and a 0 as 0.

    A grace period of 0 must arrive as 0 too, so the API refuses it instead of it turning into 7."""
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as values:
        values.write("restorePoints:\n  maxBytesPerAgent: 214748364800\n  garageMinFreeBytes: 0\n")
        values.write("  transfer:\n    pvcGraceDays: 0\n")
        values.flush()
        documents = render("--values", values.name)
    api = next(d for d in documents if d["kind"] == "Deployment" and d["metadata"]["name"] == "restore-points-test")
    env = {entry["name"]: entry.get("value") for entry in api["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["RESTORE_POINT_MAX_BYTES_PER_AGENT"] == "214748364800", env["RESTORE_POINT_MAX_BYTES_PER_AGENT"]
    assert env["RESTORE_POINT_GARAGE_MIN_FREE_BYTES"] == "0", "a Garage reserve of 0 is dropped"
    assert env["RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS"] == "0", "a grace period of 0 is replaced"


def main() -> None:
    check_deploy_passthrough()
    check_byte_counts()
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
    for name in ("RESTORE_POINT_MAX_BYTES_PER_AGENT", "RESTORE_POINT_GARAGE_MIN_FREE_BYTES"):
        assert name not in env, f"{name} is set although the chart's value is empty"
    print("API jobs worker chart checks passed")
    check_event_worker_environment(documents)
    print("API event worker chart checks passed")


def check_event_worker_environment(documents: list[dict[str, Any]]) -> None:
    """Event handlers restart Agents (a Bot's quarantine restarts its Parent Agent), and a
    start builds the Agent's workload from the API's settings: without them the runtime
    image is empty and the cluster rejects the Deployment. The worker takes all of them
    but the memory settings key and the Garage management token, which only the API and
    the jobs worker hold."""
    containers = {
        d["metadata"]["name"]: d["spec"]["template"]["spec"]["containers"][0]
        for d in documents
        if d["kind"] == "Deployment"
    }
    api, worker = containers["restore-points-test"], containers["restore-points-test-worker"]
    api_only_env = {"MEMORY_RUNTIME_SERVICE_KEY"}
    assert any(entry["name"] in api_only_env for entry in api["env"]), "render with memory on"
    assert worker["env"] == [entry for entry in api["env"] if entry["name"] not in api_only_env], (
        "the event worker does not take the API's Agent start environment"
    )
    provisioner = yaml.safe_load((CHART / "values.yaml").read_text())["artifacts"]["provisionerSecret"]
    api_secrets = [ref["secretRef"]["name"] for ref in api["envFrom"]]
    worker_secrets = [ref["secretRef"]["name"] for ref in worker["envFrom"]]
    assert provisioner in api_secrets, "render with artifacts on"
    assert worker_secrets == [name for name in api_secrets if name != provisioner], (
        "the event worker does not load the API's Agent start Secrets, or holds the Garage management token"
    )


if __name__ == "__main__":
    main()
