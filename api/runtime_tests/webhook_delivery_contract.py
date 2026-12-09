"""Shared contract: a "No channel post" Agent Webhook job is created without delivery by the real runtime.

The probe loads the Agent trigger listener inside the image and lets it build the job,
then hands that job to the runtime's own scheduler code. No chat platform is configured,
and none is needed: the contract is about what the runtime stores, not about a send.
"""

import json
import subprocess
from pathlib import Path

LISTENER = Path(__file__).parents[1] / "domains" / "agents" / "scripts" / "agent-trigger-server.py"
JOB_NAME = "agentbarn-hook-0199f1d2000070008000000000000001-1"
PROMPT = "Read PROJ-1 with your Jira tools and reply on the ticket."

HERMES_PROBE = """
import importlib.util, json, os, sys, tempfile

os.environ["HERMES_HOME"] = tempfile.mkdtemp()
os.environ["SLACK_HOME_CHANNEL"] = "C0123456789"
sys.path.insert(0, "/opt/hermes")
spec = importlib.util.spec_from_file_location("trigger", "/contract/agent-trigger-server.py")
listener = importlib.util.module_from_spec(spec)
spec.loader.exec_module(listener)

from cron.jobs import create_job
from cron.scheduler import _resolve_delivery_targets

def created(platform):
    sent = []
    listener._request_json = lambda method, path, body=None: sent.append(body) or {"job": {"id": "probe"}}
    listener._hermes_create(%(name)r, %(prompt)r, platform)
    body = sent[0]
    # The same arguments Hermes' POST /api/jobs passes to create_job.
    job = create_job(
        prompt=body["prompt"], schedule=body["schedule"], name=body["name"], deliver=body["deliver"],
        repeat=body["repeat"], origin={"platform": "api_server", "chat_id": "api"},
    )
    return {"deliver": job["deliver"], "targets": _resolve_delivery_targets(job)}

print(json.dumps({"none": created(None), "slack": created("slack")}))
"""

OPENCLAW_PROBE = """
set -e
export HOME=$(mktemp -d) OPENCLAW_GATEWAY_TOKEN=webhook-delivery-contract
(openclaw gateway run --allow-unconfigured --port 18789 --bind loopback --token "$OPENCLAW_GATEWAY_TOKEN" \
  >"$HOME/gateway.log" 2>&1 &)
for attempt in $(seq 1 90); do
  openclaw automations list --json >/dev/null 2>&1 && break
  sleep 1
done
python3 - <<'PY'
import importlib.util, json, subprocess

spec = importlib.util.spec_from_file_location("trigger", "/contract/agent-trigger-server.py")
listener = importlib.util.module_from_spec(spec)
spec.loader.exec_module(listener)
listener._openclaw_create(%(name)r, %(prompt)r, None)
listed = json.loads(
    subprocess.run(["openclaw", "automations", "list", "--all", "--json"], check=True, capture_output=True, text=True).stdout
)
jobs = listed if isinstance(listed, list) else listed.get("jobs", [])
job = next(job for job in jobs if job.get("name") == %(name)r)
print(json.dumps({"delivery": job.get("delivery"), "sessionTarget": job.get("sessionTarget")}))
PY
"""


def _run_probe(image: str, entrypoint: str, script: str) -> dict:
    completed = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{LISTENER}:/contract/agent-trigger-server.py:ro",
            "--entrypoint",
            entrypoint,
            image,
            "-c",
            script % {"name": JOB_NAME, "prompt": PROMPT},
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-4000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])


def hermes_no_post_job_has_no_delivery_target(image: str) -> dict:
    return _run_probe(image, "/opt/hermes/.venv/bin/python", HERMES_PROBE)


def openclaw_no_post_job_has_no_delivery(image: str) -> dict:
    return _run_probe(image, "sh", OPENCLAW_PROBE)
