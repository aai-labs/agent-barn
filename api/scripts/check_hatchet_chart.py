"""Render the hatchet chart with and without a dashboard host and check what follows from it.

Without `ingress.host` the engine stays on localhost for `kubectl port-forward` and the
chart has no Ingress, so an environment that gives no host sees no change. With one, the
engine's URL, session cookie and Ingress all follow the host, and password changes from the
dashboard are off, since the token hook signs in with the password the chart keeps.

The engine refuses tokens minted under another URL, and environment health links to the
dashboard at an address Helmfile builds for the API chart, so that address must be the
engine's own URL: this checks Helmfile builds it the same way the chart does.
"""

import subprocess
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "helm/hatchet"
HELMFILE = ROOT / "helmfile.yaml.gotmpl"
HOST = "hatchet.example.test"
MIDDLEWARE = "traefik.ingress.kubernetes.io/router.middlewares"
# The same key for `--set-string`, whose path splits on unescaped dots.
MIDDLEWARE_SET = r"traefik\.ingress\.kubernetes\.io/router\.middlewares"
# The API's link to the dashboard, as Helmfile builds it from the same variable.
DASHBOARD_URL_VALUE = (
    '{{ if env "HATCHET_HOST" }}{{ printf "https://%s" (env "HATCHET_HOST") | quote }}{{ else }}""{{ end }}'
)


def render(*values: str) -> list[dict[str, Any]]:
    arguments = ["admin.password=Aa1check", "database.password=check", *values]
    result = subprocess.run(
        ["helm", "template", "hatchet", str(CHART), *(part for value in arguments for part in ("--set-string", value))],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise SystemExit(result.stderr)
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def find(documents: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [document for document in documents if document["kind"] == kind]


def engine_env(documents: list[dict[str, Any]]) -> dict[str, str]:
    (deployment,) = find(documents, "Deployment")
    (container,) = deployment["spec"]["template"]["spec"]["containers"]
    return {item["name"]: item.get("value") for item in container["env"]}


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


def check_without_host() -> None:
    documents = render()
    env = engine_env(documents)
    check(not find(documents, "Ingress"), "Without ingress.host the chart must not render an Ingress")
    check(env["SERVER_URL"] == "http://localhost:8888", f"Without a host SERVER_URL must stay on localhost: {env}")
    check(env["SERVER_AUTH_COOKIE_DOMAIN"] == "localhost", "Without a host the cookie must stay on localhost")
    check(env["SERVER_AUTH_COOKIE_INSECURE"] == "t", "Without a host the cookie must allow plain HTTP")
    check("SERVER_ALLOW_CHANGE_PASSWORD" not in env, "Without a host the engine's settings must not change")


def check_with_host() -> None:
    documents = render(f"ingress.host={HOST}", f"ingress.annotations.{MIDDLEWARE_SET}=ns-allow@kubernetescrd")
    env = engine_env(documents)
    check(env["SERVER_URL"] == f"https://{HOST}", f"SERVER_URL must be https://<host>: {env['SERVER_URL']}")
    check(env["SERVER_AUTH_COOKIE_DOMAIN"] == HOST, "The session cookie must be scoped to the host")
    check(env["SERVER_AUTH_COOKIE_INSECURE"] == "f", "The session cookie must be secure on the host")
    check(env.get("SERVER_ALLOW_CHANGE_PASSWORD") == "false", "Password changes from the dashboard must be off")
    check(env["SERVER_GRPC_BROADCAST_ADDRESS"] == "hatchet:7077", "Workers must stay on the in-namespace gRPC address")

    (ingress,) = find(documents, "Ingress")
    spec = ingress["spec"]
    (rule,) = spec["rules"]
    (path,) = rule["http"]["paths"]
    annotations = ingress["metadata"]["annotations"]
    check(spec["ingressClassName"] == "traefik", "The Ingress must use Traefik")
    check(
        rule["host"] == HOST and spec["tls"] == [{"hosts": [HOST], "secretName": "hatchet-tls"}],
        f"Bad host/TLS: {spec}",
    )
    check(
        path["path"] == "/" and path["backend"]["service"]["port"] == {"name": "http"}, "Only the HTTP port, whole host"
    )
    check(
        annotations.get("cert-manager.io/cluster-issuer") == "letsencrypt-http01", "The certificate issuer is missing"
    )
    check(annotations.get(MIDDLEWARE) == "ns-allow@kubernetescrd", "ingress.annotations must reach the Ingress")


def check_helmfile_builds_the_engine_url() -> None:
    helmfile = HELMFILE.read_text()
    check(
        'host: {{ env "HATCHET_HOST" | default "" | quote }}' in helmfile,
        "Helmfile must pass HATCHET_HOST to the hatchet release as ingress.host",
    )
    check(
        DASHBOARD_URL_VALUE in helmfile,
        "Helmfile must build the API's jobEngineDashboardUrl as https://<HATCHET_HOST>, the engine's SERVER_URL",
    )


def main() -> None:
    check_without_host()
    check_with_host()
    check_helmfile_builds_the_engine_url()
    print("Hatchet chart checks passed")


if __name__ == "__main__":
    main()
