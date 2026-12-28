"""Read-only service-to-service model configuration; never accepts Agent credentials."""

import logging
from typing import Annotated

from fastapi import APIRouter, Header
from fastapi_injector import Injected

from api.domains.agent_memory.runtime_settings_service import MemoryRuntimeSettingsService

MEMORY_RUNTIME_PREFIX = "/memory/runtime/v1"

memory_runtime_settings_router = APIRouter()


class MemoryRuntimeAccessLogFilter(logging.Filter):
    """Keep these requests, whose query names an Organization, out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn logs (client address, method, path with query, HTTP version, status).
        args = record.args
        return not (isinstance(args, tuple) and len(args) > 2 and str(args[2]).startswith(MEMORY_RUNTIME_PREFIX + "/"))


logging.getLogger("uvicorn.access").addFilter(MemoryRuntimeAccessLogFilter())


@memory_runtime_settings_router.get("/model")
def runtime_model(
    service: Annotated[MemoryRuntimeSettingsService, Injected(MemoryRuntimeSettingsService)],
    authorization: Annotated[str | None, Header()] = None,
    bank: str | None = None,
):
    return service.read(authorization, bank)
