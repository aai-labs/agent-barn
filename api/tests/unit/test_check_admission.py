import io
import subprocess
import sys

import yaml

from api.scripts import check_admission

RENDERED = """
apiVersion: apps/v1
kind: StatefulSet
metadata: {name: postgres-app}
spec:
  template:
    spec:
      serviceAccountName: postgres
      containers:
        - name: volume-stats
          resources: {requests: {memory: 16Mi}}
          volumeMounts: [{name: data, mountPath: /data}]
  volumeClaimTemplates:
    - metadata: {name: data}
---
apiVersion: batch/v1
kind: CronJob
metadata: {name: purge}
spec:
  jobTemplate:
    spec:
      template:
        spec:
          containers: [{name: purge}]
---
apiVersion: v1
kind: Service
metadata: {name: postgres-app}
"""


def test_pod_templates_cover_workloads_and_cronjobs_and_stub_claims():
    found = dict(check_admission.pod_templates(yaml.safe_load_all(RENDERED)))

    assert set(found) == {"StatefulSet/postgres-app", "CronJob/purge"}
    postgres = found["StatefulSet/postgres-app"]
    assert {"name": "data", "emptyDir": {}} in postgres["volumes"]
    assert "serviceAccountName" not in postgres
    assert postgres["containers"][0]["resources"] == {"requests": {"memory": "16Mi"}}


def test_main_fails_on_admission_rejection_and_only_warns_on_quota(monkeypatch, capsys):
    errors = {
        "volume-stats": 'pods "x" is forbidden: minimum memory usage per Container is 48Mi, but request is 16Mi',
        "purge": 'pods "x" is forbidden: exceeded quota: rq-standard, requested: limits.cpu=500m',
    }

    def run(args, *, input, **kwargs):
        container = yaml.safe_load(input)["spec"]["containers"][0]["name"]
        return subprocess.CompletedProcess(args, 1, "", errors[container])

    monkeypatch.setattr(check_admission.subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", ["check", "--namespace", "fixture"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(RENDERED))

    assert check_admission.main() == 1
    out = capsys.readouterr().out
    assert "::error::pod admission would reject StatefulSet/postgres-app" in out
    assert "::warning::quota" in out and "CronJob/purge" in out


def test_main_passes_when_everything_is_admitted(monkeypatch):
    monkeypatch.setattr(
        check_admission.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 0, "pod/x", "")
    )
    monkeypatch.setattr(sys, "argv", ["check", "--namespace", "fixture"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(RENDERED))

    assert check_admission.main() == 0


def test_main_fails_on_empty_render(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["check", "--namespace", "fixture"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))

    assert check_admission.main() == 1
