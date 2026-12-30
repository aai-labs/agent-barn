import asyncio
import logging
import socket
import struct
from concurrent.futures import ThreadPoolExecutor
from weakref import WeakKeyDictionary

from mitmproxy.addons.disable_h2c import DisableH2C
from mitmproxy.addons.errorcheck import ErrorCheck
from mitmproxy.addons.next_layer import NextLayer
from mitmproxy.addons.proxyserver import Proxyserver
from mitmproxy.connection import Client
from mitmproxy.http import HTTPFlow, Request, Response
from mitmproxy.master import Master
from mitmproxy.options import Options
from mitmproxy.proxy import layer
from mitmproxy.proxy.layers import TCPLayer
from mitmproxy.proxy.mode_servers import ProxyConnectionHandler
from mitmproxy.proxy.server_hooks import ServerConnectionHookData
from mitmproxy.tcp import TCPFlow

from api.domains.egress.authority import EgressAuthority, Passage, RefusalReason, Refused, Tunnel

QUIET_CONNECTION_SECONDS = 2 * 60 * 60
DECISION_THREADS = 32
MAX_REFUSED_BODY_BYTES = 64 * 1024
HTTP_PORT = 80
RESET_ON_CLOSE = struct.pack("ii", 1, 0)
CREDENTIAL_HEADER = "Proxy-Authorization"
PROXY_HEADERS = (CREDENTIAL_HEADER, "Proxy-Connection")
CHALLENGE_HEADERS = {"Proxy-Authenticate": 'Basic realm="agent-egress"'}
ADMITTED = "egress_admitted"
UNREACHABLE_MESSAGE = "The egress proxy could not connect to this destination."
UNCHECKED_MESSAGE = "The egress proxy did not check this address."
HTTPS_MESSAGE = "Use CONNECT to reach an https address through the egress proxy."

REFUSAL_STATUS = {
    RefusalReason.UNKNOWN_CALLER: 407,
    RefusalReason.CALLER_NOT_CHECKED: 503,
    RefusalReason.INVALID_DESTINATION: 400,
    RefusalReason.UNRESOLVED_DESTINATION: 502,
    RefusalReason.PRIVATE_DESTINATION: 403,
}


class EgressAddon:
    """Carries out what `EgressAuthority` decides about each connection, and holds no rules of its own."""

    def __init__(self, authority: EgressAuthority, server: Proxyserver) -> None:
        self._authority = authority
        self._server = server
        self._threads = ThreadPoolExecutor(DECISION_THREADS, thread_name_prefix="egress-decision")
        self._checked: WeakKeyDictionary[Client, set[tuple[str, int]]] = WeakKeyDictionary()

    async def http_connect(self, flow: HTTPFlow) -> None:
        passage = await self._decide(flow)
        if isinstance(passage, Refused):
            flow.response = _refusal(passage)
            return
        flow.metadata[ADMITTED] = True
        flow.request.host = passage.address

    def http_connect_error(self, flow: HTTPFlow) -> None:
        if flow.metadata.get(ADMITTED):
            flow.response = _answer(502, UNREACHABLE_MESSAGE)

    async def requestheaders(self, flow: HTTPFlow) -> None:
        if flow.request.scheme != "http":
            _refuse_request(flow, _answer(400, HTTPS_MESSAGE))
            return
        passage = await self._decide(flow)
        if isinstance(passage, Refused):
            _refuse_request(flow, _refusal(passage))
            return
        for header in PROXY_HEADERS:
            flow.request.headers.pop(header, None)
        flow.request.host = passage.address
        flow.request.host_header = _host_header(passage)
        flow.request.stream = True

    def responseheaders(self, flow: HTTPFlow) -> None:
        if flow.response is not None:
            flow.response.stream = True

    def next_layer(self, next_layer: layer.NextLayer) -> None:
        if next_layer.context.client in self._checked:
            next_layer.layer = TCPLayer(next_layer.context, ignore=True)

    def server_connect(self, data: ServerConnectionHookData) -> None:
        if data.server.address not in self._checked.get(data.client, ()):
            data.server.error = UNCHECKED_MESSAGE

    def tcp_message(self, flow: TCPFlow) -> None:
        flow.messages.clear()

    def done(self) -> None:
        for connection in list(self._server.connections.values()):
            _reset_client(connection)
        self._threads.shutdown(wait=False, cancel_futures=True)

    async def _decide(self, flow: HTTPFlow) -> Passage:
        request = flow.request
        passage = await asyncio.get_running_loop().run_in_executor(
            self._threads,
            self._authority.admit,
            request.headers.get(CREDENTIAL_HEADER),
            request.host,
            request.port,
        )
        if isinstance(passage, Tunnel):
            self._checked.setdefault(flow.client_conn, set()).add((passage.address, passage.port))
        return passage


def create_proxy(authority: EgressAuthority, host: str, port: int) -> Master:
    """The proxy, listening once `run()` is awaited. Must be called inside a running event loop."""
    logging.getLogger("mitmproxy").setLevel(logging.WARNING)
    options = Options(listen_host=host, listen_port=port, tcp_timeout=QUIET_CONNECTION_SECONDS, websocket=False)
    proxy = Master(options)
    server = Proxyserver()
    proxy.addons.add(EgressAddon(authority, server), DisableH2C(), NextLayer(), server, ErrorCheck())
    return proxy


def listening_port(proxy: Master) -> int | None:
    """The port the proxy accepts connections on, or None while it is not listening."""
    addresses = proxy.addons.get("proxyserver").listen_addrs()
    return addresses[0][1] if addresses else None


def _reset_client(connection: ProxyConnectionHandler) -> None:
    """Closes with a reset, which reaches a client that still has unread data waiting."""
    client = connection.transports.get(connection.client)
    if client is None or not isinstance(client.writer, asyncio.StreamWriter):
        return
    client.writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, RESET_ON_CLOSE)
    client.writer.transport.abort()


def _answer(status: int, message: str, headers: dict[str, str] | None = None) -> Response:
    return Response.make(status, message, {"Content-Type": "text/plain; charset=utf-8", **(headers or {})})


def _refusal(refused: Refused) -> Response:
    challenge = CHALLENGE_HEADERS if refused.reason is RefusalReason.UNKNOWN_CALLER else None
    return _answer(REFUSAL_STATUS[refused.reason], refused.message, challenge)


def _refuse_request(flow: HTTPFlow, answer: Response) -> None:
    if _body_may_be_large(flow.request):
        flow.kill()
    else:
        flow.response = answer


def _body_may_be_large(request: Request) -> bool:
    if "Transfer-Encoding" in request.headers:
        return True
    try:
        return int(request.headers.get("Content-Length", "0")) > MAX_REFUSED_BODY_BYTES
    except ValueError:
        return True


def _host_header(passage: Tunnel) -> str:
    name = f"[{passage.host}]" if ":" in passage.host else passage.host
    return name if passage.port == HTTP_PORT else f"{name}:{passage.port}"
