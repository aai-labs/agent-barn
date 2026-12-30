import asyncio
import base64
import binascii
import hashlib
import ipaddress
import logging
import re
import secrets
import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from uuid import UUID

from injector import inject, singleton
from prometheus_client import Counter
from sqlalchemy.exc import SQLAlchemyError

from api.domains.egress.lookups import AddressLookups
from api.domains.egress.models import AgentEgressToken, EgressOutcome, EgressRoute, NetworkAccessMode
from api.domains.egress.repository import EgressRepository
from api.infrastructure.public_http import NonPublicDestination

TOKEN_PREFIX = "aep_"
TOKEN_ENTROPY_BYTES = 32
DATABASE_THREADS = 32
MAX_HOST_LENGTH = 253
MAX_PORT = 65535
HOST_NAME = re.compile(r"[a-z0-9_-]{1,63}(?:\.[a-z0-9_-]{1,63})*")

RECORDING_FAILURES = Counter(
    "agentbarn_egress_recording_failures",
    "Connections of the egress proxy or the credential gateway whose destination could not be recorded.",
)

logger = logging.getLogger(__name__)


class RefusalReason(StrEnum):
    UNKNOWN_CALLER = "UNKNOWN_CALLER"
    CALLER_NOT_CHECKED = "CALLER_NOT_CHECKED"
    INVALID_DESTINATION = "INVALID_DESTINATION"
    UNRESOLVED_DESTINATION = "UNRESOLVED_DESTINATION"
    PRIVATE_DESTINATION = "PRIVATE_DESTINATION"


REFUSAL_MESSAGES = {
    RefusalReason.UNKNOWN_CALLER: "The egress proxy does not recognise this caller.",
    RefusalReason.CALLER_NOT_CHECKED: "The egress proxy could not check this caller. Try again shortly.",
    RefusalReason.INVALID_DESTINATION: "This is not a valid host and port.",
    RefusalReason.UNRESOLVED_DESTINATION: "This host name could not be resolved.",
    RefusalReason.PRIVATE_DESTINATION: "Private and internal addresses are not reachable through the egress proxy.",
}


@dataclass(frozen=True)
class Tunnel:
    """Connect to `address`, the one that was checked, and pass the bytes through unread."""

    agent_id: UUID
    host: str
    port: int
    address: str


@dataclass(frozen=True)
class Refused:
    reason: RefusalReason

    @property
    def message(self) -> str:
        return REFUSAL_MESSAGES[self.reason]


Passage = Tunnel | Refused


@inject
@singleton
@dataclass
class EgressAuthority:
    """Decides which connections the egress proxy accepts. The proxy only carries them out."""

    repository: EgressRepository
    lookups: AddressLookups
    _threads: ThreadPoolExecutor = field(
        init=False, default_factory=lambda: ThreadPoolExecutor(DATABASE_THREADS, thread_name_prefix="egress-database")
    )

    def mode(self, organization_id: UUID) -> NetworkAccessMode:
        """The mode an Agent of this Organization starts in now."""
        return self.repository.mode(organization_id)

    def issue_token(self, agent_id: UUID, organization_id: UUID, generation: UUID, mode: NetworkAccessMode) -> str:
        """The proxy password for one Agent generation, replacing the one before it. Only its hash is stored."""
        token = TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_ENTROPY_BYTES)
        self.repository.set_token(agent_id, organization_id, _hash(token), generation, mode)
        return token

    async def admit(self, proxy_authorization: str | None, host: str, port: int) -> Passage:
        """Decides on one connection, given its `Proxy-Authorization` header and destination, and records it."""
        token = _token(proxy_authorization)
        if token is None:
            return Refused(RefusalReason.UNKNOWN_CALLER)
        caller = await self._in_thread(self._caller, token)
        if isinstance(caller, Refused):
            return caller

        name = _host_name(host)
        if name is None or not 0 < port <= MAX_PORT:
            return Refused(RefusalReason.INVALID_DESTINATION)
        try:
            address = await self.lookups.find(caller.agent_id, name, port)
        except NonPublicDestination:
            await self._in_thread(self._record, caller, name, EgressOutcome.REFUSED)
            return Refused(RefusalReason.PRIVATE_DESTINATION)
        except socket.gaierror, UnicodeError, TimeoutError:
            return Refused(RefusalReason.UNRESOLVED_DESTINATION)
        await self._in_thread(self._record, caller, name, EgressOutcome.ALLOWED)
        return Tunnel(agent_id=caller.agent_id, host=name, port=port, address=address)

    def record_gateway_request(self, agent_id: UUID, organization_id: UUID, host: str, *, provider: str) -> None:
        """Records a host the credential gateway contacts for an Agent, unless the Agent started with the mode Off.

        Never raises: the request goes ahead whether or not it could be recorded.
        """
        name = _host_name(host)
        if name is None:
            return
        try:
            if self.repository.started_mode(agent_id) == NetworkAccessMode.OFF:
                return
            self.repository.record_destination(
                agent_id,
                organization_id,
                name,
                route=EgressRoute.GATEWAY,
                outcome=EgressOutcome.ALLOWED,
                at=datetime.now(UTC),
                provider=provider,
            )
        except SQLAlchemyError as exc:
            RECORDING_FAILURES.inc()
            logger.error("Could not record a gateway destination of agent %s: %s", agent_id, type(exc).__name__)

    def close(self) -> None:
        self.lookups.close()
        self._threads.shutdown(wait=False, cancel_futures=True)

    async def _in_thread[**P, R](self, work: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        return await asyncio.get_running_loop().run_in_executor(self._threads, partial(work, *args, **kwargs))

    def _caller(self, token: str) -> AgentEgressToken | Refused:
        try:
            caller = self.repository.authorize_token(_hash(token))
        except SQLAlchemyError as exc:
            logger.error("Could not check an egress proxy caller: %s", type(exc).__name__)
            return Refused(RefusalReason.CALLER_NOT_CHECKED)
        return caller or Refused(RefusalReason.UNKNOWN_CALLER)

    def _record(self, caller: AgentEgressToken, host: str, outcome: EgressOutcome) -> None:
        try:
            self.repository.record_destination(
                caller.agent_id,
                caller.organization_id,
                host,
                route=EgressRoute.PROXY,
                outcome=outcome,
                at=datetime.now(UTC),
            )
        except SQLAlchemyError as exc:
            RECORDING_FAILURES.inc()
            logger.error("Could not record a destination of agent %s: %s", caller.agent_id, type(exc).__name__)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _token(proxy_authorization: str | None) -> str | None:
    scheme, _, encoded = (proxy_authorization or "").partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode()
    except binascii.Error, ValueError:
        return None
    password = decoded.partition(":")[2]
    return password if password.startswith(TOKEN_PREFIX) else None


def _host_name(host: str) -> str | None:
    """`host` as it is resolved and recorded, or None when it is neither a host name nor an address."""
    try:
        return str(ipaddress.IPv6Address(host.removeprefix("[").removesuffix("]"))) if "%" not in host else None
    except ValueError:
        pass
    try:
        name = host.lower().removesuffix(".").encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return name if len(name) <= MAX_HOST_LENGTH and HOST_NAME.fullmatch(name) else None
