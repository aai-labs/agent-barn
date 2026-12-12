"""The monitoring chart's hook Job runs as agent-farm-user; check the SA's Role
grants what it needs on clusters where k8s/agent-farm-user*.yaml is the only
grant (client and public clusters via deploy.sh / deploy-public.yml). On the
shared cluster the tenant chart grants more, so a gap here only shows up
there.

Usage: python sa_permissions_test.py <repo root>
"""

import pathlib
import sys

import yaml

ROOT = pathlib.Path(sys.argv[1])
MANIFESTS = ["k8s/agent-farm-user.yaml", "k8s/agent-farm-user.staging.yaml"]
# files/litellm_metrics_key.py reads the Secret before deciding to keep or
# rewrite the key.
NEEDED = [("get", "litellm-metrics-key"), ("create", None), ("update", "litellm-metrics-key")]
# helm/hindsight/files/generate_key.py reads the retained hashes before rotating.
NEEDED += [("get", "hindsight-litellm-hashes"), ("update", "hindsight-litellm-hashes")]
# Public cluster only: k8s/agent-farm-user.yaml is the sole grant. The shared
# cluster's tenant Role already allows get on every Secret.
PUBLIC_ONLY = [("get", "hindsight-litellm-hashes")]
# Prometheus service discovery and kube-state-metrics run as agent-farm-user
# too, and read these in the namespace. kube-state-metrics' claim sizes keep
# the Agent volume alerts from firing on a host's disk. Public cluster only:
# the shared cluster's tenant Role already allows reading them.
READ_PUBLIC_ONLY = ["pods", "services", "endpoints", "persistentvolumeclaims"]


def allows(rules, verb, name):
    for r in rules:
        if "" not in r.get("apiGroups", []) or "secrets" not in r.get("resources", []):
            continue
        if verb not in r.get("verbs", []):
            continue
        names = r.get("resourceNames")
        if not names or (name is not None and name in names):
            return True
    return False


def reads(rules, resource):
    return any(
        "" in r.get("apiGroups", [])
        and resource in r.get("resources", [])
        and not r.get("resourceNames")
        and {"get", "list", "watch"} <= set(r.get("verbs", []))
        for r in rules
    )


failures = []
for path in MANIFESTS:
    role = next(
        d for d in yaml.safe_load_all((ROOT / path).read_text()) if d and d.get("kind") == "Role"
    )
    needed = list(NEEDED)
    if path == "k8s/agent-farm-user.yaml":
        needed.extend(PUBLIC_ONLY)
    for verb, name in needed:
        if not allows(role["rules"], verb, name):
            failures.append(f"{path}: Role doesn't allow {verb} on secrets/{name or '*'}")
    if path == "k8s/agent-farm-user.yaml":
        for resource in READ_PUBLIC_ONLY:
            if not reads(role["rules"], resource):
                failures.append(f"{path}: Role doesn't allow get/list/watch on {resource}")

if failures:
    print("SA permission checks FAILED:")
    for f in failures:
        print(f"  - {f}")
    sys.exit(1)
print("SA permission checks passed")
