import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

from api.core.config import Config

APP_REDIRECT = "https://app.example/cb"
CODE_VERIFIER = "connected-app-verifier-" + "v" * 40
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def code_challenge(verifier: str = CODE_VERIFIER) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def an_app_has_a_code(access_mode: str = "FULL", client_name: str | None = "Notes App"):
    """Register an app, unless `client_name` is None to reuse the last one, send the person through authorize,
    and approve it with `access_mode`."""

    def step(context):
        if client_name is not None:
            registered = context.client.post(
                "/api/v1/oauth/register", json={"client_name": client_name, "redirect_uris": [APP_REDIRECT]}
            )
            context.oauth_client_id = registered.json()["client_id"]
        context.oauth_resource = context.injector.get(Config).organization_mcp_url(context.organization.id)
        started = context.client.get(
            "/api/v1/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": context.oauth_client_id,
                "redirect_uri": APP_REDIRECT,
                "code_challenge": code_challenge(),
                "code_challenge_method": "S256",
                "resource": context.oauth_resource,
            },
            follow_redirects=False,
        )
        request_id = parse_qs(urlsplit(started.headers["location"]).query)["request"][0]
        approved = context.client.post(
            f"/api/v1/oauth/authorization-requests/{request_id}/approve",
            json={"access_mode": access_mode},
            headers={"Authorization": f"Bearer {context.access_token}"},
        )
        context.oauth_code = parse_qs(urlsplit(approved.json()["redirect_url"]).query)["code"][0]

    return step


def exchange_code(context, **overrides: str):
    form = {
        "grant_type": "authorization_code",
        "code": context.oauth_code,
        "redirect_uri": APP_REDIRECT,
        "client_id": context.oauth_client_id,
        "code_verifier": CODE_VERIFIER,
        "resource": context.oauth_resource,
        **overrides,
    }
    return context.client.post("/api/v1/oauth/token", data=form, headers=FORM)


def refresh_tokens(context, refresh_token: str):
    return context.client.post(
        "/api/v1/oauth/token",
        data={"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": context.oauth_client_id},
        headers=FORM,
    )


def there_is_a_connected_app(access_mode: str = "FULL", client_name: str | None = "Notes App"):
    def step(context):
        an_app_has_a_code(access_mode, client_name)(context)
        context.oauth_tokens = exchange_code(context).json()

    return step
