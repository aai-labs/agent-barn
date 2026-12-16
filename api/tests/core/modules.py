import os
from typing import TypeVar

from fastapi import FastAPI
from fastapi_injector import attach_injector
from injector import Injector
from starlette.routing import Mount
from starlette.testclient import TestClient

from api.api_app import create_app
from api.communications_app import create_communications_app
from api.core.config import get_config
from api.core.utils import create_modules
from api.gateway_app import create_gateway_app
from api.ingest_app import create_ingest_app


def prepare_injector(modules=None):
    def step(context):
        default_modules = create_modules()
        modules_final = default_modules + (modules or [])
        context.injector = Injector(modules=modules_final)

    return step


_shared_api_app: FastAPI | None = None


def _api_app_for(injector: Injector) -> FastAPI:
    """One API app per test process, re-pointed at each test's injector.

    FastAPI builds every route's dependency graph on an app's first request
    (~400 routes, 0.2-0.5s), so a fresh app per test paid that on every test.
    Tests do not mutate the app, so the only per-test state is the injector each
    (sub)app resolves dependencies from. ``create_app`` reads one setting, whether
    the memory settings route is mounted; tests of that route build their own app.
    """
    global _shared_api_app
    if _shared_api_app is None:
        _shared_api_app = create_app(injector=injector)
    apps = [_shared_api_app] + [
        route.app for route in _shared_api_app.routes if isinstance(route, Mount) and isinstance(route.app, FastAPI)
    ]
    for app in apps:
        attach_injector(app, injector)
    return _shared_api_app


def prepare_api_server():
    def step(context):
        context.app = _api_app_for(context.injector)

    return step


def create_test_client():
    def step(context):
        context.client = TestClient(context.app)

    return step


def prepare_gateway_server():
    def step(context):
        context.gateway_app = create_gateway_app(injector=context.injector)
        context.gateway_client = TestClient(context.gateway_app)

    return step


def prepare_ingest_server():
    def step(context):
        context.ingest_app = create_ingest_app(injector=context.injector)
        context.ingest_client = TestClient(context.ingest_app)

    return step


def prepare_communications_server():
    def step(context):
        context.communications_app = create_communications_app(injector=context.injector)
        context.communications_client = TestClient(context.communications_app)

    return step


def set_env_variable(vars_dict: dict[str, str]):
    def step(context):
        from api.tests.core.givenpy import LambdaWith

        previous = {key: os.environ.get(key) for key in vars_dict}
        get_config.cache_clear()
        for key, value in vars_dict.items():
            os.environ[key] = value

        def restore():
            get_config.cache_clear()
            for key, prior_value in previous.items():
                if prior_value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = prior_value

        return LambdaWith(lambda: None, restore)

    return step


C = TypeVar("C")
