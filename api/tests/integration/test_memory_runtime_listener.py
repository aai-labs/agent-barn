"""The product API process serves the memory settings listener on a port of its own."""

import asyncio
import signal
import socket
import threading
import time
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import httpx
import pytest
import uvicorn
from hamcrest import assert_that, equal_to, has_entries, is_
from injector import Injector

from api.api_app import create_app
from api.core.config import Config
from api.memory_runtime_app import memory_runtime_listener
from api.tests.core.givenpy import given, then, when
from api.tests.steps.agent_memory import agent_memory_api_setup

PATH = "/memory/runtime/v1/model"
SERVICE_KEY = "listener-contract-service-key"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def listener_is_configured(key: str = SERVICE_KEY, port: int | None = None):
    def step(context):
        config = context.injector.get(Config)
        config.memory_runtime_service_key = key
        config.memory_runtime_port = free_port() if port is None else port
        context.listener_port = config.memory_runtime_port
        context.api_port = free_port()

    return step


@contextmanager
def product_api_is_served(context):
    """Run the product API the way `fastapi run` does: uvicorn with the app's lifespan.

    Startup seeding is replaced: it is not under test, and its default Platform
    Administrator collides with the fixture's User.
    """
    with patch("api.api_app.create_injector", return_value=MagicMock()), patch("api.api_app.seed_aai_cli_skills"):
        with _served(context) as started:
            yield started


@contextmanager
def _served(context):
    server = uvicorn.Server(
        uvicorn.Config(create_app(injector=context.injector), host="127.0.0.1", port=context.api_port, log_config=None)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started and thread.is_alive():
        assert time.monotonic() < deadline, "the product API did not start"
        time.sleep(0.05)
    try:
        yield server.started
    finally:
        server.should_exit = True
        thread.join(30)


def get(port: int, path: str = PATH, token: str | None = None) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.get(f"http://127.0.0.1:{port}{path}", headers=headers, trust_env=False, timeout=10)


def is_listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def test_the_settings_route_is_served_on_its_own_port_and_not_on_the_product_api():
    with given(agent_memory_api_setup(listener_is_configured())) as context:
        with when("the product API starts"), product_api_is_served(context) as started:
            assert_that(started, is_(True))

            with then("the listener port answers only its dedicated credential"):
                response = get(context.listener_port, token=SERVICE_KEY)
                assert_that(response.status_code, equal_to(200), response.text)
                assert_that(response.json(), has_entries(model=context.injector.get(Config).memory_default_model))
                assert_that(get(context.listener_port, token="another-key").status_code, equal_to(401))
                assert_that(get(context.listener_port).status_code, equal_to(401))

            with then("the product API port does not serve or describe the route"):
                assert_that(get(context.api_port, token=SERVICE_KEY).status_code, equal_to(404))
                assert_that(get(context.api_port, f"/api/v1{PATH}", token=SERVICE_KEY).status_code, equal_to(404))
                schema = get(context.api_port, "/api/v1/openapi.json")
                assert_that(schema.status_code, equal_to(200))
                assert_that("memory/runtime" in schema.text, is_(False))

            with then("the listener exposes none of the product API"):
                assert_that(get(context.listener_port, "/api/v1/health").status_code, equal_to(404))
                assert_that(get(context.listener_port, "/openapi.json").status_code, equal_to(404))
                assert_that(get(context.listener_port, "/docs").status_code, equal_to(404))

        with then("the listener closes with the product API"):
            assert_that(is_listening(context.listener_port), is_(False))


@pytest.mark.parametrize("key,port", [("", None), (SERVICE_KEY, 0)])
def test_nothing_listens_without_both_the_settings_key_and_a_port(key, port):
    with given(agent_memory_api_setup(listener_is_configured(key=key, port=port))) as context:
        probe_port = context.listener_port or free_port()
        with when("the product API starts"), product_api_is_served(context) as started:
            assert_that(started, is_(True))
            assert_that(get(context.api_port, "/api/v1/health").status_code, equal_to(200))

            with then("the listener port stays closed"):
                assert_that(is_listening(probe_port), is_(False))
                assert_that("memory-runtime-listener" in [t.name for t in threading.enumerate()], is_(False))


# uvicorn ends a server thread that cannot start with SystemExit.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_the_product_api_does_not_start_when_the_listener_port_is_taken():
    with given(agent_memory_api_setup(listener_is_configured())) as context:
        with product_api_is_served(context) as started:
            assert_that(started, is_(True), "the product API must start while the port is free")

        with socket.socket() as occupied:
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            occupied.bind(("0.0.0.0", context.listener_port))
            occupied.listen()
            with when("the product API starts"), product_api_is_served(context) as started:
                with then("startup fails instead of running without the listener"):
                    assert_that(started, is_(False))
                    assert_that(is_listening(context.api_port), is_(False))


def test_the_process_is_terminated_when_the_listener_stops_by_itself():
    config = Config.model_construct(memory_runtime_service_key=SERVICE_KEY, memory_runtime_port=free_port())
    terminated = threading.Event()

    async def stop_at_once(_server):
        return None

    async def run():
        async with memory_runtime_listener(config, Injector()):
            await asyncio.to_thread(terminated.wait, 10)

    with (
        patch.object(uvicorn.Server, "main_loop", stop_at_once),
        patch("api.memory_runtime_app.os.kill", side_effect=lambda *_: terminated.set()) as kill,
    ):
        asyncio.run(run())

    assert_that(kill.call_args.args[1], equal_to(signal.SIGTERM))
