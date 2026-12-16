#!/usr/bin/env python3
"""Keeps a Hatchet worker token in a Kubernetes Secret for the jobs worker.

Runs after every install and upgrade of the engine. It mints a token only when the
Secret holds none the engine accepts (first install, or the engine's signing keys were
lost) or the one it holds is close to expiry; otherwise it changes nothing, so the
worker is not handed a new token on every deploy. Tokens it replaces are left to
expire: the engine's REST API refused to revoke one for the tenant owner (403).
"""

import base64
import json
import os
import ssl
import time
import urllib.error
import urllib.request

ENGINE = os.environ["HATCHET_URL"]
TENANT = os.environ["HATCHET_TENANT_ID"]
SECRET_NAME = os.environ["TOKEN_SECRET_NAME"]
TOKEN_NAME = os.environ["TOKEN_NAME"]
EXPIRES_IN = os.environ["TOKEN_EXPIRES_IN"]
RENEW_BEFORE_SECONDS = int(os.environ["TOKEN_RENEW_BEFORE_DAYS"]) * 86400
SERVICE_ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"
APISERVER = "https://kubernetes.default.svc"


def request(url, method="GET", body=None, headers=None, context=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})}
    )
    return urllib.request.urlopen(req, timeout=15, context=context)


def wait_for_engine():
    for attempt in range(36):
        try:
            request(f"{ENGINE}/api/ready").read()
            return
        except Exception as exc:  # noqa: BLE001 - any failure means "not ready yet"
            print(f"  engine not ready ({attempt + 1}/36): {exc}", flush=True)
            time.sleep(5)
    raise SystemExit("The engine did not become ready after 3 minutes")


def expires_at(token):
    """The token's `exp` claim, or 0 when it cannot be read."""
    try:
        payload = token.split(".")[1]
        return int(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"])
    except Exception:  # noqa: BLE001 - an unreadable token is a token to replace
        return 0


def accepted(token):
    try:
        request(f"{ENGINE}/api/v1/tenants/{TENANT}/workflows?limit=1", headers={"Authorization": f"Bearer {token}"})
        return True
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return False
        raise


def mint():
    login = request(
        f"{ENGINE}/api/v1/users/login",
        method="POST",
        body={"email": os.environ["ADMIN_EMAIL"], "password": os.environ["ADMIN_PASSWORD"]},
    )
    # Sent back by hand: the cookie is scoped to the dashboard's domain, not this Service's.
    cookie = "; ".join(value.split(";")[0] for value in login.headers.get_all("Set-Cookie") or [])
    created = request(
        f"{ENGINE}/api/v1/tenants/{TENANT}/api-tokens",
        method="POST",
        body={"name": TOKEN_NAME, "expiresIn": EXPIRES_IN},
        headers={"Cookie": cookie},
    )
    return json.loads(created.read())["token"]


class Secrets:
    def __init__(self):
        self.namespace = open(f"{SERVICE_ACCOUNT}/namespace").read().strip()
        self.headers = {"Authorization": f"Bearer {open(f'{SERVICE_ACCOUNT}/token').read().strip()}"}
        self.context = ssl.create_default_context(cafile=f"{SERVICE_ACCOUNT}/ca.crt")
        self.url = f"{APISERVER}/api/v1/namespaces/{self.namespace}/secrets"

    def read(self):
        try:
            found = request(f"{self.url}/{SECRET_NAME}", headers=self.headers, context=self.context)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        value = json.loads(found.read()).get("data", {}).get("HATCHET_CLIENT_TOKEN", "")
        return base64.b64decode(value).decode() or None

    def write(self, token, exists):
        body = {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": SECRET_NAME, "namespace": self.namespace},
            "data": {"HATCHET_CLIENT_TOKEN": base64.b64encode(token.encode()).decode()},
        }
        if exists:
            request(f"{self.url}/{SECRET_NAME}", method="PUT", body=body, headers=self.headers, context=self.context)
        else:
            request(self.url, method="POST", body=body, headers=self.headers, context=self.context)


def main():
    wait_for_engine()
    secrets = Secrets()
    current = secrets.read()
    if current and expires_at(current) - time.time() > RENEW_BEFORE_SECONDS and accepted(current):
        print(f"Secret '{SECRET_NAME}' holds a token the engine accepts; nothing to do", flush=True)
        return
    secrets.write(mint(), exists=current is not None)
    print(f"Minted a worker token into Secret '{SECRET_NAME}'", flush=True)


if __name__ == "__main__":
    main()
