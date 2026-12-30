import asyncio
import logging

import uvicorn
from fastapi import FastAPI, Response
from mitmproxy.master import Master
from prometheus_client import REGISTRY

import api.domains.agents.models
import api.domains.organizations.models  # noqa: F401
from api.core.metrics import CONTENT_TYPE_LATEST, render_metrics
from api.core.utils import create_injector
from api.domains.egress.authority import EgressAuthority
from api.domains.egress.proxy import create_proxy, listening_port

HOST = "0.0.0.0"
PROXY_PORT = 3128
STATUS_PORT = 8003


def create_status_app(proxy: Master) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    async def health():
        return Response(status_code=503 if listening_port(proxy) is None else 204)

    @app.get("/metrics")
    async def metrics():
        return Response(content=render_metrics(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    return app


async def main() -> None:
    """The egress proxy process: the proxy, and its health and metrics on a separate port."""
    proxy = create_proxy(create_injector().get(EgressAuthority), HOST, PROXY_PORT)
    status = uvicorn.Server(uvicorn.Config(create_status_app(proxy), host=HOST, port=STATUS_PORT, access_log=False))
    running = [asyncio.create_task(proxy.run()), asyncio.create_task(status.serve())]
    await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
    status.should_exit = True
    proxy.shutdown()
    await asyncio.gather(*running)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
