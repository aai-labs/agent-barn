"""The Internal API serves Ingest and Hindsight's settings route, each to its own caller."""

import logging
import socket
import threading
import time
from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
import uvicorn
from hamcrest import assert_that, contains_string, equal_to, has_item, not_
from starlette.testclient import TestClient

from api.api_app import create_app
from api.core.config import Config
from api.internal_app import create_internal_app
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
        context.internal_client = TestClient(create_internal_app(injector=context.injector))

    return step


def get(client: TestClient, path: str = PATH, token: str | None = None):
    return client.get(path, headers={"Authorization": f"Bearer {token}"} if token else {})


@contextmanager
def internal_api_is_served(context):
    """Run it under uvicorn, which is what writes the access log."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_internal_app(injector=context.injector)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "the Internal API did not start"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(30)


def test_hindsight_reads_its_settings_from_the_internal_api():
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        response = get(context.internal_client, token=SERVICE_KEY)

        assert_that(response.status_code, equal_to(200), response.text)
        assert_that(response.json(), equal_to({"model": context.injector.get(Config).memory_default_model}))


@pytest.mark.parametrize("token", [None, "another-key", "backend-service-test-key", "user-access-token"])
def test_the_settings_route_refuses_every_other_credential(token):
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        token = context.access_token if token == "user-access-token" else token
        response = get(context.internal_client, f"{PATH}?bank={BANK}", token=token)

        assert_that(response.status_code, equal_to(401))
        assert_that(response.json(), equal_to({"detail": "Invalid memory service credential."}))


def test_ingest_neither_lists_the_settings_route_nor_accepts_its_credential():
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        with then("no schema lists the settings route"):
            for schema_path in ("/openapi.json", "/ingest/v1/openapi.json"):
                schema = get(context.internal_client, schema_path)
                assert_that(schema.status_code, equal_to(200))
                assert_that(schema.text, not_(contains_string("memory/runtime")))
            assert_that(get(context.internal_client, "/memory/runtime/v1/openapi.json").status_code, equal_to(404))

        with then("Ingest is still served and refuses Hindsight's key"):
            paths = get(context.internal_client, "/ingest/v1/openapi.json").json()["paths"]
            assert_that(paths, has_item("/agents/{agent_id}/events"))
            refused = context.internal_client.post(
                f"/ingest/v1/agents/{uuid4()}/events",
                json={"events": []},
                headers={"Authorization": f"Bearer {SERVICE_KEY}"},
            )
            assert_that(refused.status_code, equal_to(401))


def test_the_product_api_does_not_serve_the_settings_route():
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        product = TestClient(create_app(injector=context.injector))
        assert_that(get(product, "/api/v1/health").status_code, equal_to(200))
        for path in (PATH, f"/api{PATH}", f"/api/v1{PATH}"):
            assert_that(get(product, path, token=SERVICE_KEY).status_code, equal_to(404))


@pytest.mark.parametrize(
    "path,refusal",
    [
        ("/agent-artifacts/runtime/artifacts", 401),
        ("/workflow-runtime/v1/attempts/0198a1f0-0000-7000-8000-000000000002/handoff", 409),
    ],
)
def test_the_runtime_routes_on_the_internal_api_refuse_users_and_hindsight(path, refusal):
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        assert_that(get(context.internal_client, f"/ingest/v1{path}").status_code, equal_to(401))
        for token in (context.access_token, SERVICE_KEY):
            assert_that(get(context.internal_client, f"/ingest/v1{path}", token=token).status_code, equal_to(refusal))


def test_the_settings_route_is_not_served_without_the_settings_key():
    with given(agent_memory_api_setup(settings_key_is(""))) as context:
        assert_that(get(context.internal_client, "/ingest/v1/openapi.json").status_code, equal_to(200))
        assert_that(get(context.internal_client, token=SERVICE_KEY).status_code, equal_to(404))


def test_settings_requests_leave_no_access_log_line(caplog):
    with given(agent_memory_api_setup(settings_key_is(SERVICE_KEY))) as context:
        with caplog.at_level(logging.INFO, logger="uvicorn.access"), internal_api_is_served(context) as origin:
            with when("Hindsight, a refused client and an Agent call the Internal API"):
                headers = {"Authorization": f"Bearer {SERVICE_KEY}"}
                settings = httpx.get(f"{origin}{PATH}?bank=not-a-bank", headers=headers, trust_env=False)
                refused = httpx.get(f"{origin}{PATH}?bank={BANK}", trust_env=False)
                ingest = httpx.get(f"{origin}/ingest/v1/openapi.json", trust_env=False)

        assert_that([settings.status_code, refused.status_code, ingest.status_code], equal_to([422, 401, 200]))
        lines = [record.getMessage() for record in caplog.records if record.name == "uvicorn.access"]
        assert_that(lines, has_item(contains_string("GET /ingest/v1/openapi.json")))
        assert_that("\n".join(lines), not_(contains_string("/memory/runtime")))
        assert_that("\n".join(lines), not_(contains_string("bank=")))
