import asyncio
import logging
import os
import signal
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi_injector import attach_injector
from injector import Injector
from uvicorn.protocols.http.auto import AutoHTTPProtocol

from api.core.config import Config
from api.core.utils import create_injector
from api.domains.agent_memory.runtime_settings_routes import memory_runtime_settings_router

logger = logging.getLogger(__name__)


def create_memory_runtime_app(injector: Injector | None = None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(memory_runtime_settings_router, prefix="/memory/runtime/v1")
    attach_injector(app, injector or create_injector())
    return app


class _NoAccessLogProtocol(AutoHTTPProtocol):  # type: ignore[misc, valid-type]
    """uvicorn's ``access_log=False`` empties the process-wide ``uvicorn.access`` logger,
    which would silence the product API's access log too, so only this listener's
    connections skip it."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.access_log = False


@asynccontextmanager
async def memory_runtime_listener(config: Config, injector: Injector) -> AsyncIterator[None]:
    """Serve the settings app on its own port from the calling process.

    The app is one read-only route, and a process of its own cost as much memory as a
    second copy of the API. It stays a separate listener so ingress, and the product API's
    routes, middleware and schema, never reach it. It runs on a thread with its own event
    loop and worker threads: the product server keeps its signal handlers and thread limit.

    Startup fails if the port cannot be bound, and the process is terminated if the
    listener ever stops by itself, so a missing listener restarts the workload.
    """
    if not (config.memory_runtime_service_key and config.memory_runtime_port):
        yield
        return

    server = uvicorn.Server(
        uvicorn.Config(
            create_memory_runtime_app(injector),
            host="0.0.0.0",
            port=config.memory_runtime_port,
            http=_NoAccessLogProtocol,
            lifespan="off",
            # Both would reconfigure the loggers the product server already set up.
            log_config=None,
            log_level=None,
            # The product server has already drained by the time this one is asked to stop.
            timeout_graceful_shutdown=5,
        )
    )
    stopping = threading.Event()

    def run() -> None:
        try:
            server.run()
        finally:
            if server.started and not stopping.is_set():
                logger.critical("Memory settings listener stopped unexpectedly; terminating the process")
                os.kill(os.getpid(), signal.SIGTERM)

    thread = threading.Thread(target=run, name="memory-runtime-listener", daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError(f"Memory settings listener failed to start on port {config.memory_runtime_port}")
        await asyncio.sleep(0.05)
    try:
        yield
    finally:
        stopping.set()
        server.should_exit = True
        await asyncio.to_thread(thread.join)
