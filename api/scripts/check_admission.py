"""Dry-run every rendered pod template through the cluster's admission before a deploy.

A StatefulSet or Deployment that the API server accepts can still have its pods
rejected: LimitRange and other pod admission rules apply to Pods, not to the
workloads that create them, so `kubectl apply --dry-run=server` of the workload
passes. A single-replica StatefulSet deletes its pod before creating the new one,
so a rejected pod means the service is down until someone fixes the chart.

This reads the `helmfile template` output on stdin, turns each pod template into
a Pod, and creates it with `--dry-run=server` in the target namespace. Any
rejection fails the check, except an exceeded ResourceQuota: the dry run counts
the pods the rollout is about to replace, so a quota rejection here does not mean
the real rollout will fail. Those are printed as warnings.
"""

import argparse
import json
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import yaml

WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job"}
QUOTA_MARKER = "exceeded quota"


def pod_templates(documents: Iterable[Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield (label, pod spec) for every pod template in the rendered manifests."""
    for doc in documents:
        if not isinstance(doc, dict):
            continue
        kind = doc.get("kind")
        name = (doc.get("metadata") or {}).get("name", "?")
        spec = doc.get("spec") or {}
        if kind == "CronJob":
            spec = (spec.get("jobTemplate") or {}).get("spec") or {}
        elif kind not in WORKLOAD_KINDS:
            continue
        template = (spec.get("template") or {}).get("spec")
        if not template:
            continue
        claims = [(c.get("metadata") or {}).get("name") for c in spec.get("volumeClaimTemplates") or []]
        yield f"{kind}/{name}", probe_spec(template, [c for c in claims if c])


def probe_spec(template: dict[str, Any], claim_names: list[str]) -> dict[str, Any]:
    """The pod spec to dry-run: the template, made creatable outside its controller.

    StatefulSet claim templates become emptyDir volumes so the mounts resolve, and the
    service account is dropped so a release's not-yet-created account doesn't fail the
    check. Neither changes the resources that pod admission looks at.
    """
    spec = json.loads(json.dumps(template))
    volumes = spec.setdefault("volumes", [])
    present = {v.get("name") for v in volumes}
    volumes.extend({"name": n, "emptyDir": {}} for n in claim_names if n not in present)
    spec.pop("serviceAccountName", None)
    spec.pop("serviceAccount", None)
    return spec


def probe_pod(spec: dict[str, Any]) -> dict[str, Any]:
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"generateName": "admission-probe-"}, "spec": spec}


def dry_run(kubectl: list[str], pod: dict[str, Any]) -> str:
    """Return the API server's rejection, or "" when it would admit the pod."""
    result = subprocess.run(
        [*kubectl, "create", "--dry-run=server", "--validate=false", "-o", "name", "-f", "-"],
        input=json.dumps(pod),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    return "" if result.returncode == 0 else (result.stderr.strip() or f"kubectl exited {result.returncode}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--kubeconfig", type=Path)
    args = parser.parse_args()
    kubectl = ["kubectl", "--namespace", args.namespace, "--request-timeout=60s"]
    if args.kubeconfig:
        kubectl += ["--kubeconfig", str(args.kubeconfig)]

    rejected, warned, checked = [], [], 0
    for label, spec in pod_templates(yaml.safe_load_all(sys.stdin)):
        checked += 1
        error = dry_run(kubectl, probe_pod(spec))
        if not error:
            continue
        (warned if QUOTA_MARKER in error else rejected).append(f"{label}: {error}")

    for line in warned:
        print(f"::warning::quota (ignored, the rollout replaces existing pods): {line}")
    for line in rejected:
        print(f"::error::pod admission would reject {line}")
    print(f"Checked {checked} pod templates: {len(rejected)} rejected, {len(warned)} quota warnings.")
    if not checked:
        print("::error::no pod templates found on stdin; is the helmfile template output empty?")
        return 1
    return 1 if rejected else 0


if __name__ == "__main__":
    sys.exit(main())
