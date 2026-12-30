"""Outbound leg of the credential gateway.

Kept behind an injectable seam so the forward path is testable without patching
``httpx`` globally, and so a future implementation (connection pooling per upstream,
circuit breaking) is a binding change rather than a rewrite.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from injector import singleton

from api.infrastructure.public_http import NonPublicDestination, pin_to_public_address

#: Headers that describe one hop and must not be copied onto the next one.
HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)

#: Request headers the gateway owns and never forwards from the agent. ``authorization``
#: carries the agent's gateway token and is replaced by the provider's real credential;
#: ``host`` and ``content-length`` are recomputed for the upstream request.
GATEWAY_OWNED_REQUEST_HEADERS = frozenset({"authorization", "host", "content-length"})

DEFAULT_TIMEOUT = 30
#: Bounded so a redirect loop cannot pin a gateway worker.
_MAX_REDIRECTS = 5


@dataclass(frozen=True)
class UpstreamResponse:
    status_code: int
    content: bytes
    headers: dict[str, str] = field(default_factory=dict)


class UpstreamUnreachable(Exception):
    """The upstream could not be reached. Distinct from an upstream error status."""


class UpstreamBusy(Exception):
    """The provider already has its maximum number of requests in flight."""


def sanitize_request_headers(headers: dict[str, str]) -> dict[str, str]:
    """Drop what the agent must not dictate before the plugin adds real auth."""
    return {
        name: value
        for name, value in headers.items()
        if name.lower() not in GATEWAY_OWNED_REQUEST_HEADERS and name.lower() not in HOP_BY_HOP_HEADERS
    }


def sanitize_response_headers(headers: dict[str, str]) -> dict[str, str]:
    """Strip hop-by-hop headers and any length/encoding the client would recompute."""
    return {
        name: value
        for name, value in headers.items()
        if name.lower() not in HOP_BY_HOP_HEADERS and name.lower() not in {"content-length", "content-encoding"}
    }


@singleton
class UpstreamForwarder:
    def send(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, str],
        content: bytes,
        sensitive_headers: frozenset[str] = frozenset({"authorization"}),
        timeout: float = DEFAULT_TIMEOUT,
        public_only: bool = False,
        on_destination: Callable[[str], None] | None = None,
    ) -> UpstreamResponse:
        """Send one upstream request, following redirects with care.

        Redirects are followed here rather than handed back to the agent so credential
        handling stays inside the gateway. Credential headers are retained only while
        the redirect stays on the same origin (scheme, host and effective port): carrying one onto a host the provider
        redirected us to would hand it to whoever controls that host. Plugins identify
        provider-specific credential headers such as Pipedrive's ``x-api-token``. Agent
        internet access remains unrestricted; redirect handling does not rely on egress
        confinement.

        ``public_only`` is for providers whose host the user chose: each hop, redirects
        included, is resolved, refused unless public HTTPS, and pinned to what was checked.

        ``on_destination`` is told the host of each hop just before it is contacted.
        """
        try:
            with httpx.Client(timeout=timeout, follow_redirects=False) as client:
                current_url = url
                current_headers = dict(headers)
                origin = httpx.URL(url)
                origin_key = (origin.scheme, origin.host, origin.port)
                for _ in range(_MAX_REDIRECTS + 1):
                    pinned = pin_to_public_address(current_url) if public_only else None
                    if on_destination is not None:
                        on_destination(httpx.URL(current_url).host)
                    response = client.request(
                        method,
                        pinned.url if pinned else current_url,
                        headers={**current_headers, **pinned.headers} if pinned else current_headers,
                        params=params or None,
                        content=content or None,
                        extensions=pinned.extensions if pinned else None,
                    )
                    location = response.headers.get("location")
                    if not (response.is_redirect and location):
                        return UpstreamResponse(
                            status_code=response.status_code,
                            content=response.content,
                            headers=sanitize_response_headers(dict(response.headers)),
                        )
                    current_url = str(httpx.URL(current_url).join(location))
                    target = httpx.URL(current_url)
                    if (target.scheme, target.host, target.port) != origin_key:
                        current_headers = {
                            k: v for k, v in current_headers.items() if k.lower() not in sensitive_headers
                        }
                    # A redirect target carries its own query; resending ours would
                    # duplicate or contradict it.
                    params = {}
                raise UpstreamUnreachable(f"Exceeded {_MAX_REDIRECTS} redirects")
        except (httpx.HTTPError, NonPublicDestination) as exc:
            raise UpstreamUnreachable(str(exc)) from exc
