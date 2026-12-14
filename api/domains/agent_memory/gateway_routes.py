import asyncio
import json
from collections.abc import Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi_injector import Injected

from api.domains.agent_memory.gateway_models import MemoryAccess
from api.domains.agent_memory.gateway_service import MemoryGatewayService
from api.infrastructure.hindsight.client import HindsightResponse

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
    forwarding = service.forward(access, request.method, path, payload)
    # Only read-only recall is dropped with its caller. Writes keep running, as before,
    # so a runtime that stops waiting never loses a retain or an Organization save.
    if not service.cancels_on_disconnect(request.method, path):
        result = await forwarding
    elif (result := await _unless_disconnected(request, forwarding)) is None:
        # Nobody is left to read this; the upstream request was already closed.
        return Response(status_code=499)
    return Response(content=result.content, status_code=result.status_code, media_type="application/json")


async def _unless_disconnected(
    request: Request, forwarding: Coroutine[Any, Any, HindsightResponse]
) -> HindsightResponse | None:
    """OpenClaw aborts automatic recall at 10 s; close the gateway's Hindsight request too.

    Returns None when the Agent disconnected first.
    """
    task = asyncio.ensure_future(forwarding)
    disconnected = asyncio.ensure_future(_disconnect(request))
    try:
        await asyncio.wait({task, disconnected}, return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        task.cancel()
        raise
    finally:
        disconnected.cancel()
    if not task.done():
        task.cancel()
        await asyncio.wait({task})
    return None if task.cancelled() else task.result()


async def _disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass
