import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi_injector import Injected

from api.domains.agent_memory.gateway_models import MemoryAccess
from api.domains.agent_memory.gateway_service import MemoryGatewayService

memory_gateway_router = APIRouter()


def memory_access(
    service: Annotated[MemoryGatewayService, Injected(MemoryGatewayService)],
    authorization: Annotated[str | None, Header()] = None,
) -> MemoryAccess:
    return service.authenticate(authorization)


@memory_gateway_router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
async def memory_request(
    path: str,
    request: Request,
    access: Annotated[MemoryAccess, Depends(memory_access)],
    service: Annotated[MemoryGatewayService, Injected(MemoryGatewayService)],
) -> Response:
    payload = None
    if service.accepts_payload(request.method, path):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 2 * 1024 * 1024:
                raise HTTPException(413, "Agent Memory request is too large.")
        try:
            payload = json.loads(body) if body else None
        except ValueError, UnicodeDecodeError:
            raise HTTPException(422, "Invalid Agent Memory request.") from None
    forwarding = asyncio.ensure_future(service.forward(access, request.method, path, payload))
    watcher = asyncio.ensure_future(_cancel_on_disconnect(request, forwarding))
    try:
        result = await forwarding
    except asyncio.CancelledError:
        if not watcher.done():
            raise
        # Nobody is left to read this; the upstream request was already closed.
        return Response(status_code=499)
    finally:
        watcher.cancel()
    return Response(content=result.content, status_code=result.status_code, media_type="application/json")


async def _cancel_on_disconnect(request: Request, forwarding: asyncio.Future) -> None:
    """Runtimes abandon slow recalls (Hermes at 8 s, OpenClaw at 10 s); stop Hindsight too."""
    while (await request.receive())["type"] != "http.disconnect":
        pass
    forwarding.cancel()
