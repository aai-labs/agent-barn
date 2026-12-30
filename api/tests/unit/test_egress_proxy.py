import asyncio
import contextlib
import socket
import sys
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import cast
from uuid import uuid7

import httpx
import pytest
from hamcrest import (
    assert_that,
    contains_exactly,
    contains_string,
    empty,
    equal_to,
    has_entries,
    has_length,
    not_,
    starts_with,
)

from api.domains.egress.authority import EgressAuthority, Passage, RefusalReason, Refused, Tunnel
from api.domains.egress.proxy import MAX_REFUSED_BODY_BYTES, create_proxy, listening_port
from api.egress_main import create_status_app

LOCAL = "127.0.0.1"
HOST = "api.example.com"
CREDENTIAL = "Basic YWdlbnQ6YWVwX3Rva2Vu"
TLS_CLIENT_HELLO_START = bytes.fromhex("16030100050100000100")
WAIT_SECONDS = 10
UNREAD_BYTES = 20_000_000


@dataclass
class DecidingAuthority:
    decide: Callable[[str, int], Passage]
    asked: list[tuple[str | None, str, int]] = field(default_factory=list)

    async def admit(self, proxy_authorization: str | None, host: str, port: int) -> Passage:
        self.asked.append((proxy_authorization, host, port))
        return self.decide(host, port)

    def close(self) -> None:
        pass


@dataclass
class Upstream:
    port: int = 0
    received: list[bytes] = field(default_factory=list)


def _tunnel(host: str, port: int) -> Passage:
    return Tunnel(agent_id=uuid7(), host=host, port=port, address=LOCAL)


def _refuse(reason: RefusalReason) -> Callable[[str, int], Passage]:
    return lambda _host, _port: Refused(reason)


def _broken(_host: str, _port: int) -> Passage:
    raise RuntimeError("bug")


@asynccontextmanager
async def _proxy(authority: DecidingAuthority):
    proxy = create_proxy(cast(EgressAuthority, authority), LOCAL, 0)
    running = asyncio.create_task(proxy.run())
    try:
        while (port := listening_port(proxy)) is None:
            await asyncio.sleep(0.01)
        yield proxy, port
    finally:
        proxy.shutdown()
        await running


@asynccontextmanager
async def _upstream(greeting: bytes = b"", reply: Callable[[bytes], bytes] = lambda data: b"echo:" + data):
    upstream = Upstream()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        writer.write(greeting)
        with contextlib.suppress(ConnectionError):
            while data := await reader.read(65536):
                upstream.received.append(data)
                writer.write(reply(data))
        writer.close()

    server = await asyncio.start_server(serve, LOCAL, 0)
    upstream.port = server.sockets[0].getsockname()[1]
    try:
        yield upstream
    finally:
        server.close()


def _run(scenario: Callable[[], Awaitable[None]]) -> None:
    async def limited():
        await asyncio.wait_for(scenario(), WAIT_SECONDS)

    asyncio.run(limited())


async def _connect(proxy_port: int, target_port: int):
    reader, writer = await asyncio.open_connection(LOCAL, proxy_port)
    writer.write(
        f"CONNECT {HOST}:{target_port} HTTP/1.1\r\nHost: {HOST}\r\nProxy-Authorization: {CREDENTIAL}\r\n\r\n".encode()
    )
    head = await reader.readuntil(b"\r\n\r\n")
    return reader, writer, head.decode()


async def _request(proxy_port: int, request: str) -> str:
    reader, writer = await asyncio.open_connection(LOCAL, proxy_port)
    writer.write(request.encode())
    try:
        return (await reader.read(65536)).decode()
    finally:
        writer.close()


def _http_reply(_data: bytes) -> bytes:
    return b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"


def test_a_connection_is_passed_through_unread_to_the_checked_address():
    async def scenario():
        authority = DecidingAuthority(_tunnel)
        async with _upstream() as upstream, _proxy(authority) as (_, port):
            reader, writer, head = await _connect(port, upstream.port)
            writer.write(TLS_CLIENT_HELLO_START)
            echoed = await reader.readexactly(len(b"echo:" + TLS_CLIENT_HELLO_START))
            writer.close()

            assert_that(head, starts_with("HTTP/1.1 200"))
            assert_that(echoed, equal_to(b"echo:" + TLS_CLIENT_HELLO_START))
            assert_that(upstream.received, contains_exactly(TLS_CLIENT_HELLO_START))
            assert_that(authority.asked, equal_to([(CREDENTIAL, HOST, upstream.port)]))

    _run(scenario)


def test_a_server_that_speaks_first_is_heard():
    async def scenario():
        async with _upstream(greeting=b"hello") as upstream, _proxy(DecidingAuthority(_tunnel)) as (_, port):
            reader, writer, _head = await _connect(port, upstream.port)

            assert_that(await reader.readexactly(5), equal_to(b"hello"))
            writer.close()

    _run(scenario)


@pytest.mark.parametrize(
    ("reason", "status"),
    [
        (RefusalReason.UNKNOWN_CALLER, 407),
        (RefusalReason.CALLER_NOT_CHECKED, 503),
        (RefusalReason.INVALID_DESTINATION, 400),
        (RefusalReason.UNRESOLVED_DESTINATION, 502),
        (RefusalReason.PRIVATE_DESTINATION, 403),
    ],
)
def test_a_refused_connection_never_reaches_the_destination(reason, status):
    async def scenario():
        async with _upstream() as upstream, _proxy(DecidingAuthority(_refuse(reason))) as (_, port):
            _reader, writer, head = await _connect(port, upstream.port)
            writer.close()
            plain = await _request(port, f"GET http://{HOST}:{upstream.port}/ HTTP/1.1\r\nHost: {HOST}\r\n\r\n")

            for answer in (head, plain):
                assert_that(answer, starts_with(f"HTTP/1.1 {status}"))
                assert_that("Proxy-Authenticate: Basic" in answer, equal_to(status == 407))
            assert_that(plain, contains_string(Refused(reason).message))
            assert_that(upstream.received, empty())

    _run(scenario)


def test_nothing_is_connected_when_the_decision_fails():
    async def scenario():
        async with _upstream() as upstream, _proxy(DecidingAuthority(_broken)) as (_, port):
            _reader, writer, head = await _connect(port, upstream.port)
            writer.close()
            plain = await _request(port, f"GET http://{LOCAL}:{upstream.port}/ HTTP/1.1\r\nHost: {LOCAL}\r\n\r\n")

            assert_that(head, starts_with("HTTP/1.1 502"))
            assert_that(plain, starts_with("HTTP/1.1 502"))
            assert_that(upstream.received, empty())

    _run(scenario)


def test_an_unreachable_destination_is_reported():
    async def scenario():
        async with _upstream() as upstream:
            closed_port = upstream.port
        async with _proxy(DecidingAuthority(_tunnel)) as (_, port):
            reader, writer, head = await _connect(port, closed_port)
            body = (await reader.read(1024)).decode()
            writer.close()

            assert_that(head, starts_with("HTTP/1.1 502"))
            assert_that(body, equal_to("The egress proxy could not connect to this destination."))

    _run(scenario)


def test_a_plain_http_request_is_forwarded_without_the_proxy_token():
    async def scenario():
        authority = DecidingAuthority(_tunnel)
        async with _upstream(reply=_http_reply) as upstream, _proxy(authority) as (_, port):
            answer = await _request(
                port,
                f"POST http://{HOST}:{upstream.port}/items?page=2 HTTP/1.1\r\nHost: other.example.com\r\n"
                f"Proxy-Authorization: {CREDENTIAL}\r\nProxy-Connection: keep-alive\r\nContent-Length: 4\r\n\r\nbody",
            )
            sent = b"".join(upstream.received).decode()

            assert_that(answer, starts_with("HTTP/1.1 200"))
            assert_that(authority.asked, equal_to([(CREDENTIAL, HOST, upstream.port)]))
            assert_that(sent, starts_with("POST /items?page=2 HTTP/1.1\r\n"))
            assert_that(sent, contains_string(f"Host: {HOST}:{upstream.port}\r\n"))
            assert_that(sent, not_(contains_string("Proxy-")))
            assert_that(sent.endswith("body"), equal_to(True))

    _run(scenario)


def test_a_plain_http_response_is_passed_on_before_it_ends():
    async def scenario():
        def unfinished(_data: bytes) -> bytes:
            return b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\nfirst part"

        async with _upstream(reply=unfinished) as upstream, _proxy(DecidingAuthority(_tunnel)) as (_, port):
            reader, writer = await asyncio.open_connection(LOCAL, port)
            writer.write(f"GET http://{HOST}:{upstream.port}/ HTTP/1.1\r\nHost: {HOST}\r\n\r\n".encode())

            await reader.readuntil(b"first part")
            writer.close()

    _run(scenario)


def test_a_plain_http_request_is_passed_on_before_it_ends():
    async def scenario():
        async with _upstream(reply=_http_reply) as upstream, _proxy(DecidingAuthority(_tunnel)) as (_, port):
            _reader, writer = await asyncio.open_connection(LOCAL, port)
            writer.write(
                f"POST http://{HOST}:{upstream.port}/ HTTP/1.1\r\nHost: {HOST}\r\n"
                "Content-Length: 1000\r\n\r\nfirst part".encode()
            )

            while b"first part" not in b"".join(upstream.received):
                await asyncio.sleep(0.01)
            writer.close()

    _run(scenario)


def test_each_request_on_a_kept_connection_is_decided():
    async def scenario():
        def only_the_first_host(host: str, port: int) -> Passage:
            return _tunnel(host, port) if host == HOST else Refused(RefusalReason.PRIVATE_DESTINATION)

        authority = DecidingAuthority(only_the_first_host)
        async with _upstream(reply=_http_reply) as upstream, _proxy(authority) as (_, port):
            async with httpx.AsyncClient(proxy=f"http://{LOCAL}:{port}", trust_env=False) as client:
                allowed = await client.get(f"http://{HOST}:{upstream.port}/")
                refused = await client.get(f"http://internal.example.com:{upstream.port}/")

            assert_that([allowed.status_code, refused.status_code], equal_to([200, 403]))
            assert_that(authority.asked, has_length(2))
            assert_that(upstream.received, has_length(1))

    _run(scenario)


@pytest.mark.parametrize("body", [f"Content-Length: {MAX_REFUSED_BODY_BYTES + 1}", "Transfer-Encoding: chunked"])
def test_a_refused_request_with_a_large_body_is_closed_instead_of_read(body):
    async def scenario():
        async with _proxy(DecidingAuthority(_refuse(RefusalReason.UNKNOWN_CALLER))) as (_, port):
            answer = await _request(port, f"POST http://{HOST}/ HTTP/1.1\r\nHost: {HOST}\r\n{body}\r\n\r\n")

            assert_that(answer, not_(contains_string("HTTP/1.1 2")))

    _run(scenario)


def test_a_quiet_connection_is_kept_for_two_hours():
    async def scenario():
        async with _upstream() as upstream, _proxy(DecidingAuthority(_tunnel)) as (proxy, port):
            _reader, writer, _head = await _connect(port, upstream.port)
            (connection,) = proxy.addons.get("proxyserver").connections.values()

            assert_that(connection.timeout_watchdog.timeout, equal_to(7200))
            writer.close()

    _run(scenario)


def _read_until_closed(client: socket.socket) -> None:
    while client.recv(65536):
        pass


@pytest.mark.skipif(sys.platform == "win32", reason="asyncio on Windows never closes with a reset")
def test_stopping_resets_a_client_that_has_not_read_everything():
    async def scenario():
        async with _upstream(greeting=b"x" * UNREAD_BYTES) as upstream:
            with socket.socket() as client:
                async with _proxy(DecidingAuthority(_tunnel)) as (_, port):
                    client.connect((LOCAL, port))
                    client.sendall(f"CONNECT {HOST}:{upstream.port} HTTP/1.1\r\nHost: {HOST}\r\n\r\n".encode())
                    await asyncio.sleep(0.5)

                with pytest.raises(ConnectionResetError):
                    await asyncio.to_thread(_read_until_closed, client)

    _run(scenario)


def test_health_follows_whether_the_proxy_is_listening():
    async def scenario():
        async with _proxy(DecidingAuthority(_tunnel)) as (proxy, _):
            transport = httpx.ASGITransport(app=create_status_app(proxy))
            async with httpx.AsyncClient(transport=transport, base_url="http://status") as client:
                assert_that((await client.get("/health")).status_code, equal_to(204))
                metrics = await client.get("/metrics")
                assert_that(metrics.text, contains_string("agentbarn_egress_recording_failures_total"))
                assert_that(metrics.headers, has_entries({"content-type": starts_with("text/plain")}))

        proxy = create_proxy(cast(EgressAuthority, DecidingAuthority(_tunnel)), LOCAL, 0)
        transport = httpx.ASGITransport(app=create_status_app(proxy))
        async with httpx.AsyncClient(transport=transport, base_url="http://status") as client:
            assert_that((await client.get("/health")).status_code, equal_to(503))

    _run(scenario)
