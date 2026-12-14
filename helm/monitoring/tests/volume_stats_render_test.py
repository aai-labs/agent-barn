"""Render checks for platform volume figures (AF-544): every platform volume gets the
volume-stats sidecar, mounted read-only and named by its claim, and Garage, which reports
its own disks, lets Prometheus reach its metrics.

Usage: python volume_stats_render_test.py <repo root>
"""

import pathlib
import subprocess
import sys

import yaml

ROOT = pathlib.Path(sys.argv[1])
SCRIPT = (ROOT / "helm/monitoring/files/volume_stats.py").read_text()
PORT = 9101

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


def render(release, chart, *extra):
    out = subprocess.run(
        ["helm", "template", release, str(ROOT / chart), "--namespace", "agent-farm", *extra],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def find(docs, kind, name):
    for d in docs:
        if d.get("kind") == kind and d["metadata"]["name"] == name:
            return d
    failures.append(f"no {kind} {name} rendered")
    return None


def check_sidecar(where, pod_spec, volume, claim, configmap):
    containers = {c["name"]: c for c in pod_spec.get("containers", [])}
    sidecar = containers.get("volume-stats")
    if sidecar is None:
        failures.append(f"{where}: no volume-stats container")
        return
    mounts = {m["name"]: m for m in sidecar.get("volumeMounts", [])}
    data = mounts.get(volume)
    check(data is not None and data.get("readOnly") is True, f"{where}: {volume} not mounted read-only")
    check(data is not None and data.get("mountPath") == "/volume", f"{where}: {volume} not at /volume")
    env = {e["name"]: e for e in sidecar.get("env", [])}
    check(env.get("CLAIM", {}).get("value") == claim, f"{where}: CLAIM is {env.get('CLAIM')}, want {claim}")
    if "$(POD_NAME)" in claim:
        names = [e["name"] for e in sidecar.get("env", [])]
        check(
            env.get("POD_NAME", {}).get("valueFrom", {}).get("fieldRef", {}).get("fieldPath") == "metadata.name",
            f"{where}: POD_NAME not from metadata.name",
        )
        check(
            "POD_NAME" in names and names.index("POD_NAME") < names.index("CLAIM"),
            f"{where}: POD_NAME must come before CLAIM",
        )
    ports = {p.get("name"): p for p in sidecar.get("ports", [])}
    check(ports.get("volume-stats", {}).get("containerPort") == PORT, f"{where}: no volume-stats port {PORT}")
    resources = sidecar.get("resources", {})
    check(
        resources.get("requests", {}).keys() >= {"cpu", "memory"} and resources.get("limits", {}).get("memory"),
        f"{where}: resources not set explicitly",
    )
    security = sidecar.get("securityContext", {})
    check(security.get("readOnlyRootFilesystem") is True, f"{where}: root file system writable")
    check(security.get("runAsNonRoot") is True, f"{where}: may run as root")
    check(security.get("allowPrivilegeEscalation") is False, f"{where}: privilege escalation allowed")
    volumes = {v["name"]: v for v in pod_spec.get("volumes", [])}
    script_mount = next((m for m in sidecar.get("volumeMounts", []) if m["mountPath"] == "/opt/volume-stats"), None)
    check(script_mount is not None, f"{where}: script not mounted at /opt/volume-stats")
    if script_mount is not None:
        source = volumes.get(script_mount["name"], {}).get("configMap", {}).get("name")
        check(source == configmap, f"{where}: script from ConfigMap {source}, want {configmap}")


def check_script(docs, name):
    configmap = find(docs, "ConfigMap", name)
    if configmap is not None:
        check(configmap["data"].get("volume_stats.py") == SCRIPT, f"ConfigMap {name} does not hold the script")


# Each postgres release: its one claim, data-<pod>.
postgres = render("postgres-app", "helm/postgres", "--set", "db.user=u,db.password=p,db.name=d")
statefulset = find(postgres, "StatefulSet", "postgres-app")
if statefulset is not None:
    check_sidecar(
        "postgres", statefulset["spec"]["template"]["spec"], "data", "data-$(POD_NAME)", "postgres-app-volume-stats"
    )
check_script(postgres, "postgres-app-volume-stats")

# Prometheus server (a Deployment with one claim) and Alertmanager (a StatefulSet).
monitoring = render("monitoring", "helm/monitoring", "-f", str(ROOT / "helm/monitoring/tests/web-auth-values.yaml"))
server = find(monitoring, "Deployment", "monitoring-prometheus-server")
if server is not None:
    check_sidecar(
        "prometheus server",
        server["spec"]["template"]["spec"],
        "storage-volume",
        "monitoring-prometheus-server",
        "monitoring-volume-stats",
    )
alertmanager = find(monitoring, "StatefulSet", "monitoring-alertmanager")
if alertmanager is not None:
    check_sidecar(
        "alertmanager",
        alertmanager["spec"]["template"]["spec"],
        "storage",
        "storage-$(POD_NAME)",
        "monitoring-volume-stats",
    )
check_script(monitoring, "monitoring-volume-stats")
# The server's claim is named as the sidecar says.
find(monitoring, "PersistentVolumeClaim", "monitoring-prometheus-server")

# Prometheus finds the sidecars and Garage, and every volume series carries its node
# (the node disk alert groups by it).
server_config = find(monitoring, "ConfigMap", "monitoring-prometheus-server")
if server_config is not None:
    jobs = {j["job_name"]: j for j in yaml.safe_load(server_config["data"]["prometheus.yml"])["scrape_configs"]}
    for name in ("agent", "volume-stats", "garage"):
        job = jobs.get(name)
        if job is None:
            failures.append(f"no {name} scrape job")
            continue
        targets = {r.get("target_label"): r for r in job.get("relabel_configs", [])}
        check(
            targets.get("node", {}).get("source_labels") == ["__meta_kubernetes_pod_node_name"],
            f"{name} scrape job does not set node",
        )
    garage_job = jobs.get("garage", {})
    claim = next((r for r in garage_job.get("metric_relabel_configs", []) if r.get("target_label") == "claim"), None)
    check(
        claim is not None and claim.get("source_labels") == ["volume", "pod"] and claim.get("separator") == "-",
        "garage scrape job does not name the claim <volume>-<pod>",
    )

# Garage reports its own disks on the admin port; Prometheus must be let in.
garage = render("garage", "helm/garage")
policy = find(garage, "NetworkPolicy", "garage")
if policy is not None:
    admitted = [
        peer.get("podSelector", {}).get("matchLabels", {})
        for rule in policy["spec"].get("ingress", [])
        if any(p.get("port") == 3903 for p in rule.get("ports", []))
        for peer in rule.get("from", [])
    ]
    check(
        {"app.kubernetes.io/name": "prometheus", "app.kubernetes.io/component": "server"} in admitted,
        f"garage NetworkPolicy does not admit the Prometheus server to 3903: {admitted}",
    )

if failures:
    print("volume-stats render checks FAILED:")
    for f in failures:
        print(f"  - {f}")
    sys.exit(1)
print("volume-stats render checks passed")
