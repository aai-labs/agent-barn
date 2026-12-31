"""An Agent checks a Listen-in channel for other Agents' answers just before it posts there."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import status
from hamcrest import assert_that, contains_exactly, empty, equal_to, has_entries, has_length, is_, none, not_none
from prometheus_client import REGISTRY
from sqlmodel import Session, select
from starlette.testclient import TestClient

from api.domains.agents.repository import AgentRepository
from api.domains.communications.models import CommunicationConnection, CommunicationPlatform, ListenInPost
from api.infrastructure.crypto import encrypt_token
from api.ingest_app import create_ingest_app
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

ROOM = "C0ROOM"
THREAD = "1767168000.000100"
OUTCOMES = ("posted", "posted_after_refusal", "refused", "refused_again")


def _listening_agents(
    *names: str,
    platform: CommunicationPlatform = CommunicationPlatform.SLACK,
    settings: dict[str, Any] | None = None,
    **connection: Any,
):
    """Agents with an ingest key of their own and a Connection that listens in on the room."""

    def step(context):
        repository: AgentRepository = context.injector.get(AgentRepository)
        context.agents = {}
        for name in names:
            there_is_an_agent(name=name)(context)
            agent = repository.get_by_id(context.agent.id)
            assert agent is not None
            agent.ingest_key_encrypted = encrypt_token(_key(name), TEST_ENCRYPTION_KEY)
            repository.save(agent)
            context.agents[name] = agent.id
            with Session(context.postgres_delegate.engine) as session:
                session.add(
                    CommunicationConnection(
                        organization_id=context.organization.id,
                        agent_id=agent.id,
                        platform_key=platform.value,
                        display_name=platform.value,
                        settings={"listen_in_channel_ids": [ROOM]} if settings is None else settings,
                        credentials_encrypted="encrypted",
                        **connection,
                    )
                )
                session.commit()
        context.client = TestClient(create_ingest_app(injector=context.injector))

    return step


def _given(listening) -> list:
    return [
        set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization(),
        listening,
    ]


def _key(name: str) -> str:
    return f"ingest-key-of-{name}"


def _url(context, name: str) -> str:
    return f"/ingest/v1/agents/{context.agents[name]}/listen-in/posts"


def _check(context, name: str, *, key: str | None = None, **changes: Any):
    body: dict[str, Any] = {
        "platform": "slack",
        "room_id": ROOM,
        "conversation_id": THREAD,
        "age_seconds": 60,
        "question": "How do I list databases?",
        "text": f"{name} says \\l",
        "seen_ids": [],
        "retry": False,
        "check_only": False,
    }
    return context.client.post(
        _url(context, name),
        json=body | changes,
        headers={"Authorization": f"Bearer {key or _key(name)}"},
    )


def _release(context, name: str, post_id: str | UUID, *, key: str | None = None):
    return context.client.delete(
        f"{_url(context, name)}/{post_id}", headers={"Authorization": f"Bearer {key or _key(name)}"}
    )


def _stored(context) -> list[ListenInPost]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(ListenInPost)).all())


def _counts() -> dict[str, float]:
    return {
        outcome: REGISTRY.get_sample_value("agentbarn_listen_in_posts_total", {"outcome": outcome}) or 0.0
        for outcome in OUTCOMES
    }


def _counted_since(before: dict[str, float]) -> dict[str, float]:
    return {outcome: count - before[outcome] for outcome, count in _counts().items() if count != before[outcome]}


def test_the_first_agent_may_post_and_the_second_is_shown_its_answer():
    with given(_given(_listening_agents("Odin", "Thor"))) as context:
        first = _check(context, "Odin")
        assert_that(first.status_code, equal_to(status.HTTP_200_OK))
        assert_that(first.json(), has_entries(allowed=True, post_id=not_none(), posts=empty()))

        second = _check(context, "Thor")
        assert_that(second.status_code, equal_to(status.HTTP_200_OK))
        assert_that(
            second.json(),
            equal_to(
                {
                    "allowed": False,
                    "post_id": None,
                    "posts": [
                        {
                            "id": first.json()["post_id"],
                            "agent_name": "Odin",
                            "question": "How do I list databases?",
                            "text": "Odin says \\l",
                        }
                    ],
                }
            ),
        )
        (stored,) = _stored(context)
        assert_that(stored.agent_id, equal_to(context.agents["Odin"]))
        assert_that(stored.organization_id, equal_to(context.organization.id))


def test_only_posts_since_the_message_arrived_count():
    with given(_given(_listening_agents("Odin", "Thor"))) as context:
        _check(context, "Odin")

        assert_that(_check(context, "Thor", age_seconds=0).json(), has_entries(allowed=True))


def test_every_outcome_is_counted_once():
    with given(_given(_listening_agents("Odin", "Thor"))) as context:
        before = _counts()
        post_id = _check(context, "Odin").json()["post_id"]
        assert_that(_counted_since(before), equal_to({"posted": 1}))

        before = _counts()
        _check(context, "Thor")
        assert_that(_counted_since(before), equal_to({"refused": 1}))

        before = _counts()
        _check(context, "Thor", retry=True)
        assert_that(_counted_since(before), equal_to({"refused_again": 1}))

        before = _counts()
        _check(context, "Thor", retry=True, seen_ids=[post_id])
        assert_that(_counted_since(before), equal_to({"posted_after_refusal": 1}))


def test_checking_only_is_a_refusal_that_records_nothing():
    with given(_given(_listening_agents("Odin"))) as context:
        before = _counts()
        response = _check(context, "Odin", check_only=True)

        assert_that(response.json(), equal_to({"allowed": False, "post_id": None, "posts": []}))
        assert_that(_stored(context), is_(empty()))
        assert_that(_counted_since(before), equal_to({"refused": 1}))


@pytest.mark.parametrize(
    ("platform", "settings", "place"),
    [
        (CommunicationPlatform.DISCORD, {"listen_in_channel_ids": ["42"]}, {"room_id": "42", "conversation_id": ""}),
        (CommunicationPlatform.DISCORD, {"listen_in_channel_ids": ["7"]}, {"room_id": "42", "conversation_id": "7"}),
        (CommunicationPlatform.TELEGRAM, {"listen_in_chat_ids": ["-100"]}, {"room_id": "-100", "conversation_id": "1"}),
    ],
    ids=["Discord channel", "Discord thread that is itself listed", "Telegram topic"],
)
def test_the_room_is_found_in_each_platforms_settings(platform, settings, place):
    with given(_given(_listening_agents("Odin", platform=platform, settings=settings))) as context:
        response = _check(context, "Odin", platform=platform.value, **place)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), has_entries(allowed=True))


@pytest.mark.parametrize(
    ("listening", "place"),
    [
        (_listening_agents("Odin"), {"room_id": "C0OTHER"}),
        (_listening_agents("Odin", settings={"listen_in_channel_ids": [THREAD]}), {}),
        (_listening_agents("Odin", settings={"channel_ids": [ROOM]}), {}),
        (_listening_agents("Odin"), {"platform": "discord"}),
        (_listening_agents("Odin", enabled=False), {}),
        (_listening_agents("Odin", retired_at=datetime.now(UTC)), {}),
    ],
    ids=[
        "another room",
        "only a Slack thread listed",
        "not a Listen-in channel",
        "no Connection for the Platform",
        "Connection off",
        "Connection retired",
    ],
)
def test_a_room_the_agent_does_not_listen_in_on_is_not_found(listening, place):
    with given(_given(listening)) as context:
        before = _counts()
        response = _check(context, "Odin", **place)

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(_stored(context), is_(empty()))
        assert_that(_counted_since(before), equal_to({}))


@pytest.mark.parametrize(
    "changes",
    [
        {"platform": "teams"},
        {"room_id": ""},
        {"room_id": "C" * 256},
        {"conversation_id": "1" * 256},
        {"age_seconds": -1},
        {"age_seconds": 21_601},
        {"question": "q" * 2001},
        {"text": ""},
        {"text": "t" * 8001},
        {"seen_ids": [str(uuid4()) for _ in range(51)]},
        {"seen_ids": ["not-an-id"]},
        {"agent_id": str(uuid4())},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_a_value_outside_the_limits_is_rejected(changes):
    with given(_given(_listening_agents("Odin"))) as context:
        assert_that(_check(context, "Odin", **changes).status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        assert_that(_stored(context), is_(empty()))


def test_the_largest_allowed_values_are_accepted():
    with given(_given(_listening_agents("Odin", settings={"listen_in_channel_ids": ["C" * 255]}))) as context:
        response = _check(
            context,
            "Odin",
            room_id="C" * 255,
            conversation_id="1" * 255,
            age_seconds=21_600,
            question="q" * 2000,
            text="t" * 8000,
            seen_ids=[str(uuid4()) for _ in range(50)],
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))


def test_a_message_without_text_can_be_answered():
    with given(_given(_listening_agents("Odin"))) as context:
        assert_that(_check(context, "Odin", question="").json(), has_entries(allowed=True))


def test_an_agent_cannot_use_another_agents_key():
    with given(_given(_listening_agents("Odin", "Thor"))) as context:
        post_id = _check(context, "Odin").json()["post_id"]

        check = _check(context, "Odin", key=_key("Thor"))
        release = _release(context, "Odin", post_id, key=_key("Thor"))

        assert_that(check.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        assert_that(release.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        assert_that(_stored(context), has_length(1))


def test_a_released_post_no_longer_stops_other_agents():
    with given(_given(_listening_agents("Odin", "Thor"))) as context:
        post_id = _check(context, "Odin").json()["post_id"]

        assert_that(_release(context, "Odin", post_id).status_code, equal_to(status.HTTP_204_NO_CONTENT))

        assert_that(_check(context, "Thor").json(), has_entries(allowed=True))


def test_an_agent_cannot_release_another_agents_post_or_an_unknown_one():
    with given(_given(_listening_agents("Odin", "Thor"))) as context:
        post_id = _check(context, "Odin").json()["post_id"]

        assert_that(_release(context, "Thor", post_id).status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(_release(context, "Odin", uuid4()).status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that([str(post.id) for post in _stored(context)], contains_exactly(post_id))
        assert_that(_check(context, "Thor").json()["post_id"], is_(none()))
