import asyncio
import base64
import logging
import socket
import threading
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from hamcrest import (
    assert_that,
    contains_exactly,
    contains_string,
    empty,
    equal_to,
    has_properties,
    instance_of,
    not_,
    only_contains,
)
from sqlalchemy.exc import OperationalError

from api.domains.egress.authority import RECORDING_FAILURES, EgressAuthority, RefusalReason, Refused, Tunnel
from api.domains.egress.lookups import LOOKUPS_PER_AGENT
from api.domains.egress.models import AgentEgressToken, EgressOutcome, EgressRoute, NetworkAccessMode
from api.domains.egress.repository import EgressRepository
from api.domains.integrations.repository import IntegrationRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

WAIT_SECONDS = 10
RESOLVE = "api.infrastructure.public_http.socket.getaddrinfo"
PUBLIC = "140.82.121.6"
DATABASE_DOWN = OperationalError("SELECT host", {"host": "secret-host.example.com"}, Exception("down"))

_GIVEN = [
    set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization(),
    there_is_an_agent(),
]


def _basic(password: str, user: str = "agent") -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def _started(context) -> str:
    runtime = context.injector.get(IntegrationRepository).begin(context.agent.id, {})
    token = context.injector.get(EgressAuthority).issue_token(
        context.agent.id, context.organization.id, runtime.generation, NetworkAccessMode.WATCH
    )
    return _basic(token)


def _resolves_to(*addresses: str):
    real = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        if kwargs.get("type") != socket.SOCK_STREAM or args or len(kwargs) != 1:
            return real(host, port, *args, **kwargs)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in addresses]

    return patch(RESOLVE, side_effect=resolve)


def _admit(context, credential: str | None, host: str = "api.github.com", port: int = 443):
    return asyncio.run(context.injector.get(EgressAuthority).admit(credential, host, port))


def _recorded(context):
    since = datetime.now(UTC) - timedelta(hours=1)
    return context.injector.get(EgressRepository).destinations(context.organization.id, since=since, limit=10)


def test_a_known_agent_is_tunnelled_to_the_checked_address_and_recorded():
    with given(_GIVEN) as context:
        credential = _started(context)

        with _resolves_to("2606:50c0:8000::153", PUBLIC):
            passage = _admit(context, credential, "API.GitHub.com.")

        assert_that(
            passage, equal_to(Tunnel(agent_id=context.agent.id, host="api.github.com", port=443, address=PUBLIC))
        )
        assert_that(
            _recorded(context),
            contains_exactly(
                has_properties(
                    agent_id=context.agent.id,
                    host="api.github.com",
                    provider=None,
                    route=EgressRoute.PROXY,
                    outcome=EgressOutcome.ALLOWED,
                    connections=1,
                )
            ),
        )


def test_only_the_hash_of_a_token_is_stored():
    with given(_GIVEN) as context:
        token = base64.b64decode(_started(context).split()[1]).decode().partition(":")[2]

        (row,) = context.injector.get(PostgresRepositoryDelegate).find_all(AgentEgressToken)
        assert_that(row.model_dump_json(), not_(contains_string(token)))


@pytest.mark.parametrize(
    "credential",
    [
        None,
        "",
        "Basic",
        "Basic not-base64",
        "Basic " + base64.b64encode(b"\xff\xfe").decode(),
        "Basic " + base64.b64encode(b"aep_no-separator").decode(),
        "Bearer aep_token",
        _basic("agt_gateway-token"),
        _basic("aep_unknown"),
    ],
)
def test_an_unknown_caller_is_refused_before_anything_is_resolved(credential):
    with given(_GIVEN) as context, patch("api.domains.egress.lookups.public_addresses") as resolve:
        assert_that(_admit(context, credential), equal_to(Refused(RefusalReason.UNKNOWN_CALLER)))

        resolve.assert_not_called()
        assert_that(_recorded(context), empty())


def test_a_stopped_agents_token_is_refused():
    with given(_GIVEN) as context:
        credential = _started(context)
        context.injector.get(IntegrationRepository).set_state(context.agent.id, "stopped")

        assert_that(_admit(context, credential), equal_to(Refused(RefusalReason.UNKNOWN_CALLER)))


@pytest.mark.parametrize("addresses", [["10.0.0.5"], ["169.254.169.254"], ["127.0.0.1"], [PUBLIC, "10.0.0.5"]])
def test_a_private_destination_is_refused_and_recorded(addresses):
    with given(_GIVEN) as context:
        credential = _started(context)

        with _resolves_to(*addresses):
            passage = _admit(context, credential, "internal.example.com")

        assert_that(passage, equal_to(Refused(RefusalReason.PRIVATE_DESTINATION)))
        assert_that(
            _recorded(context),
            contains_exactly(has_properties(host="internal.example.com", outcome=EgressOutcome.REFUSED)),
        )


@pytest.mark.parametrize(
    ("host", "port"),
    [
        ("", 443),
        (".", 443),
        ("a..b", 443),
        ("api.github.com/path", 443),
        ("user@api.github.com", 443),
        ("api.github.com:443", 443),
        ("api github.com", 443),
        ("api.github.com\n", 443),
        ("fe80::1%eth0", 443),
        ("a" * 64 + ".com", 443),
        (".".join(["a" * 60] * 5), 443),
        ("api.github.com", 0),
        ("api.github.com", 65536),
    ],
)
def test_an_invalid_destination_is_refused_and_not_recorded(host, port):
    with given(_GIVEN) as context:
        credential = _started(context)

        assert_that(_admit(context, credential, host, port), equal_to(Refused(RefusalReason.INVALID_DESTINATION)))
        assert_that(_recorded(context), empty())


def test_a_name_that_does_not_resolve_is_refused_and_not_recorded():
    with given(_GIVEN) as context:
        credential = _started(context)

        with patch("api.domains.egress.lookups.public_addresses", side_effect=socket.gaierror):
            passage = _admit(context, credential, "nope.example.com")

        assert_that(passage, equal_to(Refused(RefusalReason.UNRESOLVED_DESTINATION)))
        assert_that(_recorded(context), empty())


@pytest.mark.parametrize(
    ("host", "recorded"),
    [("bücher.example", "xn--bcher-kva.example"), ("[2606:4700:4700:0::1111]", "2606:4700:4700::1111")],
)
def test_international_names_and_ipv6_addresses_are_recorded_in_one_form(host, recorded):
    with given(_GIVEN) as context:
        credential = _started(context)

        with patch("api.domains.egress.lookups.public_addresses", return_value=[PUBLIC]) as resolve:
            assert_that(_admit(context, credential, host), instance_of(Tunnel))

        resolve.assert_called_once_with(recorded, 443)
        assert_that(_recorded(context), contains_exactly(has_properties(host=recorded)))


def test_slow_lookups_of_one_agent_do_not_hold_up_another():
    with given(_GIVEN) as context:
        slow = _started(context)
        there_is_an_agent(name="Second Agent")(context)
        quick = _started(context)
        authority = context.injector.get(EgressAuthority)
        release = threading.Event()
        started: list[str] = []

        def resolve(host, _port):
            started.append(host)
            if host == "slow.example.com":
                release.wait(WAIT_SECONDS)
            return [PUBLIC]

        async def scenario():
            waiting = [asyncio.create_task(authority.admit(slow, "slow.example.com", 443)) for _ in range(100)]
            try:
                while len(started) < LOOKUPS_PER_AGENT:
                    await asyncio.sleep(0.01)
                passage = await authority.admit(quick, "api.github.com", 443)
                assert_that(passage, instance_of(Tunnel))
                assert_that(started, equal_to(["slow.example.com"] * LOOKUPS_PER_AGENT + ["api.github.com"]))
            finally:
                release.set()
            assert_that(await asyncio.gather(*waiting), only_contains(instance_of(Tunnel)))

        with patch("api.domains.egress.lookups.public_addresses", side_effect=resolve):
            asyncio.run(asyncio.wait_for(scenario(), WAIT_SECONDS))


def test_a_lookup_that_takes_too_long_is_refused_and_keeps_its_place_until_it_ends():
    with given(_GIVEN) as context:
        credential = _started(context)
        authority = context.injector.get(EgressAuthority)
        release = threading.Event()

        def resolve(host, _port):
            if host == "slow.example.com":
                release.wait(WAIT_SECONDS)
            return [PUBLIC]

        async def scenario():
            try:
                passage = await authority.admit(credential, "slow.example.com", 443)
                assert_that(passage, equal_to(Refused(RefusalReason.UNRESOLVED_DESTINATION)))
                assert_that(_recorded(context), empty())
                following = asyncio.create_task(authority.admit(credential, "api.github.com", 443))
                done, _ = await asyncio.wait({following}, timeout=0.3)
                assert_that(done, empty())
            finally:
                release.set()
            assert_that(await following, instance_of(Tunnel))

        with (
            patch("api.domains.egress.lookups.public_addresses", side_effect=resolve),
            patch("api.domains.egress.lookups.LOOKUPS_PER_AGENT", 1),
            patch("api.domains.egress.lookups.LOOKUP_SECONDS", 0.2),
        ):
            asyncio.run(asyncio.wait_for(scenario(), WAIT_SECONDS))


def test_a_caller_that_cannot_be_checked_is_refused():
    with given(_GIVEN) as context:
        credential = _started(context)

        with patch.object(EgressRepository, "authorize_token", side_effect=DATABASE_DOWN):
            assert_that(_admit(context, credential), equal_to(Refused(RefusalReason.CALLER_NOT_CHECKED)))


def test_watch_lets_a_connection_through_when_it_cannot_be_recorded(caplog):
    with given(_GIVEN) as context:
        credential = _started(context)
        before = RECORDING_FAILURES._value.get()

        with (
            _resolves_to(PUBLIC),
            patch.object(EgressRepository, "record_destination", side_effect=DATABASE_DOWN),
            caplog.at_level(logging.ERROR),
        ):
            assert_that(_admit(context, credential), instance_of(Tunnel))

        assert_that(RECORDING_FAILURES._value.get(), equal_to(before + 1))
        assert_that(caplog.text, contains_string(str(context.agent.id)))
        assert_that(caplog.text, not_(contains_string("secret-host")))


def test_every_refusal_has_a_message():
    assert_that([Refused(reason).message for reason in RefusalReason if not Refused(reason).message], empty())
