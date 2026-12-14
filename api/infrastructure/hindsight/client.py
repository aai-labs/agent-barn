import asyncio
import ssl
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache

import httpx
from fastapi import HTTPException
from injector import inject, singleton

from api.core.config import Config


@dataclass(frozen=True)
class HindsightResponse:
    status_code: int
    content: bytes


@cache
def _ssl_context() -> ssl.SSLContext:
    # httpx builds a verifying context per client (~3 ms); the gateway makes a client
    # per request on its event loop, so build it once.
    return httpx.create_ssl_context(trust_env=False)


@inject
@singleton
@dataclass
class HindsightClient:
    config: Config

    def request(
        self,
        method: str,
        path: str,
        payload: dict | None,
        *,
        params: Sequence[tuple[str, str]] | None = None,
    ) -> HindsightResponse:
        """`params` are built by the gateway; client query strings are never forwarded."""
        self._require_configured()
        try:
            # No environment proxy, redirect, runtime headers, or client query parameters.
            with httpx.Client(timeout=self.config.hindsight_request_timeout_seconds, trust_env=False) as client:
                response = client.request(method, **self._request_fields(method, path, payload, params))
        except httpx.HTTPError:
            raise HTTPException(502, "Agent Memory backend is unavailable.") from None
        return self._result(response)

    async def arequest(self, method: str, path: str, payload: dict | None, *, timeout: int) -> HindsightResponse:
        """`timeout` bounds the whole exchange, not each connect/read phase.

        Cancelling the awaiting task closes the upstream connection; what Hindsight
        does with work already started is up to Hindsight.
        """
        self._require_configured()
        try:
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(timeout=timeout, verify=_ssl_context(), trust_env=False) as client:
                    response = await client.request(method, **self._request_fields(method, path, payload, None))
        except TimeoutError, httpx.HTTPError:
            raise HTTPException(502, "Agent Memory backend is unavailable.") from None
        return self._result(response)

    def _require_configured(self) -> None:
        if not self.config.hindsight_base_url or not self.config.hindsight_api_key:
            raise HTTPException(503, "Agent Memory backend is not configured.")

    def _request_fields(
        self, method: str, path: str, payload: dict | None, params: Sequence[tuple[str, str]] | None
    ) -> dict:
        return {
            "url": self.config.hindsight_base_url.rstrip("/") + path,
            "headers": {"Authorization": f"Bearer {self.config.hindsight_api_key}"},
            "params": list(params) if params else None,
            "json": payload if method in {"POST", "PATCH"} else None,
        }

    @staticmethod
    def _result(response: httpx.Response) -> HindsightResponse:
        if not 200 <= response.status_code < 300:
            code = response.status_code if response.status_code in {400, 404, 409, 422, 429} else 502
            raise HTTPException(code, "Agent Memory backend rejected the request.")
        return HindsightResponse(response.status_code, response.content)
