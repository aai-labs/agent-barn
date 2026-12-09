import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from fastapi_injector import Injected

from api.domains.connected_apps.clients import ClientMetadataError
from api.domains.connected_apps.service import OAuthClientService

MAX_REGISTRATION_BYTES = 16_000
NO_STORE = {"Cache-Control": "no-store"}

oauth_router = APIRouter(prefix="/oauth", tags=["oauth"])


async def registration_metadata(request: Request) -> object:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_REGISTRATION_BYTES:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Client metadata is too large")
    try:
        return json.loads(body)
    except ValueError:
        return None


@oauth_router.post("/register", include_in_schema=False)
def register_client(
    metadata: Annotated[object, Depends(registration_metadata)],
    service: Annotated[OAuthClientService, Injected(OAuthClientService)],
) -> JSONResponse:
    try:
        registered = service.register(metadata)
    except ClientMetadataError as exc:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": exc.error, "error_description": exc.description},
            headers=NO_STORE,
        )
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=registered.model_dump(), headers=NO_STORE)
