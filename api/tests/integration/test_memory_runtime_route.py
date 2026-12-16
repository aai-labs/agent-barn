"""The product API process serves Hindsight's settings route beside, not inside, the product API."""

import logging
import socket
import threading
import time
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import httpx
import pytest
import uvicorn
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_item, not_
from starlette.testclient import TestClient

from api.api_app import create_app
from api.core.config import Config
from api.tests.core.givenpy import given, then, when
from api.tests.steps.agent_memory import agent_memory_api_setup

PATH = "/memory/runtime/v1/model"
SERVICE_KEY = "settings-route-contract-key"
BANK = "org-0198a1f0-0000-7000-8000-000000000001"


def settings_key_is(key: str):
    def step(context):
        config = context.injector.get(Config)
        config.memory_runtime_service_key = key
        config.hindsight_api_key = "backend-service-test-key"
        # The shared test app is built once; this contract depends on configuration.
        context.client = TestClient(create_app(injector=context.injector))

    return step


def get(context, path: str = PATH, token: str | None = None):
    return context.client.get(path, headers={"Authorization": f"Bearer {token}"} if token else {})


@contextmanager
def product_api_is_served(context):
    """Run the product API under uvicorn, which is what writes the access log.

    Startup seeding is replaced: it is not under test, and its default Platform
    Administrator collides with the fixture's User.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_app(injector=context.injector), host="127.0.0.1", port=port, log_config=None)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    with patch("api.api_app.create_injector", return_value=MagicMock()), patch("api.api_app.seed_aai_cli_skills"):
        thread.start()
        deadline = time.monotonic() + 30
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "the product API did not start"
            time.sleep(0.05)
        try:
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(30)


def test_the_settings_route_answers_its_dedicated_credential_on_the_product_api_port():
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        with when("Hindsight asks for the platform model"):
            response = get(context, token=SERVICE_KEY)

        with then("the route answers as the port-8004 listener does"):
            assert_that(response.status_code, equal_to(200), response.text)
            assert_that(response.json(), equal_to({"model": context.injector.get(Config).memory_default_model}))


@pytest.mark.parametrize("token", [None, "another-key", "backend-service-test-key", "user-access-token"])
def test_the_settings_route_refuses_every_other_credential(token):
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        token = context.access_token if token == "user-access-token" else token
        response = get(context, f"{PATH}?bank={BANK}", token=token)

        assert_that(response.status_code, equal_to(401))
        assert_that(response.json(), equal_to({"detail": "Invalid memory service credential."}))


def test_the_product_api_neither_lists_nor_nests_the_settings_route():
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        with then("neither OpenAPI schema lists it"):
            for schema_path in ("/openapi.json", "/api/v1/openapi.json"):
                schema = get(context, schema_path)
                assert_that(schema.status_code, equal_to(200))
                paths = list(schema.json()["paths"])
                assert_that(paths, not_(equal_to([])))
                assert_that([path for path in paths if "memory/runtime" in path], equal_to([]))

        with then("it is not part of /api, the prefix ingress routes"):
            assert_that(get(context, f"/api/v1{PATH}", token=SERVICE_KEY).status_code, equal_to(404))
            assert_that(get(context, f"/api{PATH}", token=SERVICE_KEY).status_code, equal_to(404))

        with then("it publishes no schema or docs of its own"):
            for own in ("/memory/runtime/v1/openapi.json", "/memory/runtime/v1/docs", "/memory/runtime/v1/redoc"):
                assert_that(get(context, own, token=SERVICE_KEY).status_code, equal_to(404))


def test_the_settings_route_is_not_served_without_the_settings_key():
    with given(agent_memory_api_setup(settings_key_is(""))) as context:
        assert_that(get(context, "/api/v1/health").status_code, equal_to(200))
        assert_that(get(context, token="").status_code, equal_to(404))
        assert_that(get(context, token=SERVICE_KEY).status_code, equal_to(404))


def test_requests_to_the_settings_route_leave_no_access_log_line(caplog):
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        with caplog.at_level(logging.INFO, logger="uvicorn.access"), product_api_is_served(context) as origin:
            with when("Hindsight and another client call the product API port"):
                headers = {"Authorization": f"Bearer {SERVICE_KEY}"}
                settings = httpx.get(f"{origin}{PATH}?bank=not-a-bank", headers=headers, trust_env=False)
                refused = httpx.get(f"{origin}{PATH}?bank={BANK}", trust_env=False)
                health = httpx.get(f"{origin}/api/v1/health", trust_env=False)

        assert_that([settings.status_code, refused.status_code, health.status_code], equal_to([422, 401, 200]))
        lines = [record.getMessage() for record in caplog.records if record.name == "uvicorn.access"]

        with then("the access log still records other requests"):
            assert_that(lines, has_item(contains_string("GET /api/v1/health")))

        with then("no line names the settings route or the bank"):
            assert_that("\n".join(lines), not_(contains_string("/memory/runtime")))
            assert_that("\n".join(lines), not_(contains_string("bank=")))


def test_the_port_8004_listener_is_unchanged():
    from api.memory_runtime_app import create_memory_runtime_app

    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        listener = TestClient(create_memory_runtime_app(context.injector))
        response = listener.get(PATH, headers={"Authorization": f"Bearer {SERVICE_KEY}"})

        assert_that(response.status_code, equal_to(200))
        assert_that(response.json(), has_entries(model=context.injector.get(Config).memory_default_model))
        assert_that(response.json(), equal_to(get(context, token=SERVICE_KEY).json()))
