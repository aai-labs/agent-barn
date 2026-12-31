import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from typing import Any
from uuid import uuid7

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from hamcrest import (
    assert_that,
    calling,
    contains_exactly,
    empty,
    equal_to,
    has_length,
    has_properties,
    is_,
    none,
    not_none,
    raises,
)
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, select

from api.core.config import get_config
from api.domains.communications.listen_in_post_repository import MAX_RETURNED_POSTS, ListenInPostRepository
from api.domains.communications.models import CommunicationPlatform, ListenInPost
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_an_agent,
    there_is_an_agent_in_another_org,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

PREVIOUS_REVISION = "88372a0a92ba"
LISTEN_IN_POST_REVISION = "8d3f5b1c7e42"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
TABLE = "listen_in_post"
ROOM = "C0ROOM"
THREAD = "1767168000.000100"
SIMULTANEOUS_AGENTS = 4
SLOW_INSERT_SECONDS = 1


def _there_are_agents(*names: str):
    def step(context):
        context.agents = {}
        for name in names:
            there_is_an_agent(name=name)(context)
            context.agents[name] = context.agent

    return step


def _given(*names: str) -> list:
    return [
        set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization(),
        _there_are_agents(*names),
    ]


def _repository(context) -> ListenInPostRepository:
    return context.injector.get(ListenInPostRepository)


def _post(agent, **changes) -> ListenInPost:
    values: dict[str, Any] = {
        "organization_id": agent.organization_id,
        "agent_id": agent.id,
        "platform_key": CommunicationPlatform.SLACK.value,
        "room_id": ROOM,
        "conversation_id": THREAD,
        "question": "How do I list databases?",
        "text": f"{agent.name} says \\l",
    }
    return ListenInPost(**(values | changes))


def _record(context, post: ListenInPost, *, cutoff: datetime | None = None, seen_ids=(), check_only: bool = False):
    return _repository(context).record_unless_answered(
        post,
        cutoff=cutoff or datetime.now(UTC) - timedelta(minutes=1),
        seen_ids=seen_ids,
        check_only=check_only,
    )


def _stored(context) -> list[ListenInPost]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(ListenInPost)).all())


@contextmanager
def _slow_inserts(engine):
    """Hold each insert open long enough for every other Agent to have looked at the room."""

    def wait(_connection, _cursor, statement, *_):
        if statement.startswith(f"INSERT INTO {TABLE}"):
            time.sleep(SLOW_INSERT_SECONDS)

    event.listen(engine, "before_cursor_execute", wait)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", wait)


def _insert(context, post: ListenInPost) -> None:
    with Session(context.postgres_delegate.engine) as session:
        session.add(post)
        session.commit()


def test_a_post_is_recorded_when_nobody_has_answered():
    with given(_given("Odin")) as context:
        odin = context.agents["Odin"]

        post_id, answers = _record(context, _post(odin))

        assert_that(answers, is_(empty()))
        assert_that(
            _stored(context),
            contains_exactly(
                has_properties(
                    id=post_id,
                    organization_id=odin.organization_id,
                    agent_id=odin.id,
                    platform_key="slack",
                    room_id=ROOM,
                    conversation_id=THREAD,
                    question="How do I list databases?",
                    text="Odin says \\l",
                )
            ),
        )


def test_another_agents_answer_is_returned_instead_of_recording():
    with given(_given("Odin", "Thor")) as context:
        odin_post, _ = _record(context, _post(context.agents["Odin"]))

        post_id, answers = _record(context, _post(context.agents["Thor"]))

        assert_that(post_id, is_(none()))
        assert_that(
            answers,
            contains_exactly(
                has_properties(
                    id=odin_post, agent_name="Odin", question="How do I list databases?", text="Odin says \\l"
                )
            ),
        )
        assert_that(_stored(context), has_length(1))


@pytest.mark.parametrize("retrying", [False, True], ids=["first tries", "retries"])
def test_only_one_of_several_simultaneous_posts_is_recorded(retrying: bool):
    names = [f"Agent {number}" for number in range(SIMULTANEOUS_AGENTS)]
    with given(_given("Odin", *names)) as context:
        cutoff = datetime.now(UTC) - timedelta(minutes=1)
        odin = context.agents.pop("Odin")
        seen_ids = [_record(context, _post(odin))[0]] if retrying else []
        start = Barrier(SIMULTANEOUS_AGENTS)

        def record(agent):
            post = _post(agent)
            start.wait(timeout=10)
            return _record(context, post, cutoff=cutoff, seen_ids=seen_ids)

        with (
            _slow_inserts(context.postgres_delegate.engine),
            ThreadPoolExecutor(max_workers=SIMULTANEOUS_AGENTS) as executor,
        ):
            results = list(executor.map(record, context.agents.values()))

        recorded = [post_id for post_id, _ in results if post_id is not None]
        assert_that(recorded, has_length(1))
        assert_that([post.id for post in _stored(context) if post.id not in seen_ids], equal_to(recorded))
        for post_id, answers in results:
            if post_id is None:
                assert_that([answer.id for answer in answers], equal_to(recorded))


def test_a_post_from_before_the_message_arrived_is_not_an_answer():
    with given(_given("Odin", "Thor")) as context:
        _record(context, _post(context.agents["Odin"]))

        post_id, answers = _record(context, _post(context.agents["Thor"]), cutoff=datetime.now(UTC))

        assert_that(post_id, is_(not_none()))
        assert_that(answers, is_(empty()))


@pytest.mark.parametrize(
    "elsewhere",
    [
        {"platform_key": CommunicationPlatform.DISCORD.value},
        {"room_id": "C0OTHER"},
        {"conversation_id": "1767168000.000200"},
        {"conversation_id": ""},
    ],
)
def test_a_post_in_another_place_is_not_an_answer(elsewhere):
    with given(_given("Odin", "Thor")) as context:
        _record(context, _post(context.agents["Odin"], **elsewhere))

        post_id, answers = _record(context, _post(context.agents["Thor"]))

        assert_that(post_id, is_(not_none()))
        assert_that(answers, is_(empty()))


def test_another_organizations_post_is_never_returned():
    with given([*_given("Odin"), there_is_an_agent_in_another_org()]) as context:
        _record(context, _post(context.other_org_agent))

        post_id, answers = _record(context, _post(context.agents["Odin"]))

        assert_that(post_id, is_(not_none()))
        assert_that(answers, is_(empty()))


def test_an_agents_own_post_is_not_an_answer():
    with given(_given("Odin")) as context:
        odin = context.agents["Odin"]
        _record(context, _post(odin))

        post_id, answers = _record(context, _post(odin, text="And \\dt lists the tables."))

        assert_that(post_id, is_(not_none()))
        assert_that(answers, is_(empty()))


def test_a_post_the_agent_has_seen_no_longer_stops_it_but_a_new_one_does():
    with given(_given("Odin", "Thor", "Loki")) as context:
        odin_post, _ = _record(context, _post(context.agents["Odin"]))
        thor_post, _ = _record(context, _post(context.agents["Thor"]), seen_ids=[odin_post])

        refused, answers = _record(context, _post(context.agents["Loki"]), seen_ids=[odin_post])
        allowed, _ = _record(context, _post(context.agents["Loki"]), seen_ids=[odin_post, thor_post])

        assert_that(refused, is_(none()))
        assert_that([answer.id for answer in answers], equal_to([thor_post]))
        assert_that(allowed, is_(not_none()))


MERGED_QUESTION = "How do I list databases?\n\nAnd which port is it?"


@pytest.mark.parametrize(
    ("answered", "asked", "refused"),
    [
        ("How do I list databases?", "How do I list databases?", True),
        ("Which port does Redis use?", "How do I list databases?", False),
        (MERGED_QUESTION, "How do I list databases?", True),
        ("How do I list databases?", MERGED_QUESTION, True),
        ("", "How do I list databases?", True),
        ("How do I list databases?", "", True),
        ("How do I list 100% of them?", "How do I list 100 of them?", False),
    ],
    ids=["the same", "another", "merged", "part of a merged one", "unknown", "without text", "with a wildcard"],
)
def test_after_a_refusal_only_an_answer_to_the_same_message_stops_the_agent(answered, asked, refused):
    with given(_given("Odin", "Thor", "Loki")) as context:
        seen, _ = _record(context, _post(context.agents["Odin"], question="What is a schema?"))
        _insert(context, _post(context.agents["Thor"], question=answered))

        post_id, answers = _record(context, _post(context.agents["Loki"], question=asked), seen_ids=[seen])

        assert_that((post_id is None, len(answers)), equal_to((refused, int(refused))))


def test_the_first_refusal_shows_answers_to_other_messages_too():
    with given(_given("Odin", "Thor")) as context:
        odin_post, _ = _record(context, _post(context.agents["Odin"], question="Which port does Redis use?"))

        post_id, answers = _record(context, _post(context.agents["Thor"]))

        assert_that(post_id, is_(none()))
        assert_that([answer.id for answer in answers], equal_to([odin_post]))


def test_posts_left_out_of_a_refusal_do_not_stop_the_agent_later():
    with given(_given("Odin", "Thor")) as context:
        start = datetime.now(UTC) - timedelta(seconds=30)
        for number in range(MAX_RETURNED_POSTS + 1):
            _insert(context, _post(context.agents["Odin"], created_at=start + timedelta(milliseconds=number)))
        _, shown = _record(context, _post(context.agents["Thor"]))

        post_id, answers = _record(context, _post(context.agents["Thor"]), seen_ids=[answer.id for answer in shown])

        assert_that(shown, has_length(MAX_RETURNED_POSTS))
        assert_that(post_id, is_(not_none()))
        assert_that(answers, is_(empty()))


@pytest.mark.parametrize("elsewhere", [{"conversation_id": "1767168000.000200"}, {"room_id": "C0OTHER"}])
def test_a_seen_post_from_another_place_hides_no_answers(elsewhere):
    with given(_given("Odin", "Thor")) as context:
        answer_id, _ = _record(context, _post(context.agents["Odin"]))
        later, _ = _record(context, _post(context.agents["Odin"], **elsewhere))

        _, answers = _record(context, _post(context.agents["Thor"]), seen_ids=[later])

        assert_that([answer.id for answer in answers], equal_to([answer_id]))


def test_a_seen_post_that_was_released_hides_no_answers():
    with given(_given("Odin", "Thor")) as context:
        odin = context.agents["Odin"]
        released, _ = _record(context, _post(odin))
        _repository(context).release(released, odin.id)
        answer_id, _ = _record(context, _post(odin))

        _, answers = _record(context, _post(context.agents["Thor"]), seen_ids=[released])

        assert_that([answer.id for answer in answers], equal_to([answer_id]))


def test_checking_only_records_nothing():
    with given(_given("Odin", "Thor")) as context:
        post_id, answers = _record(context, _post(context.agents["Odin"]), check_only=True)
        assert_that(post_id, is_(none()))
        assert_that(answers, is_(empty()))
        assert_that(_stored(context), is_(empty()))

        odin_post, _ = _record(context, _post(context.agents["Odin"]))
        _, answers = _record(context, _post(context.agents["Thor"]), check_only=True)
        assert_that([answer.id for answer in answers], equal_to([odin_post]))


def test_the_newest_posts_are_returned_oldest_first():
    with given(_given("Odin", "Thor")) as context:
        now = datetime.now(UTC)
        extra = 2
        for number in range(MAX_RETURNED_POSTS + extra):
            _insert(
                context,
                _post(context.agents["Odin"], text=str(number), created_at=now + timedelta(milliseconds=number)),
            )

        _, answers = _record(context, _post(context.agents["Thor"]))

        assert_that(
            [answer.text for answer in answers],
            equal_to([str(number) for number in range(extra, MAX_RETURNED_POSTS + extra)]),
        )


def test_an_agent_releases_only_its_own_post():
    with given(_given("Odin", "Thor")) as context:
        odin, thor = context.agents["Odin"], context.agents["Thor"]
        post_id, _ = _record(context, _post(odin))
        repository = _repository(context)

        assert_that(repository.release(post_id, thor.id), is_(False))
        assert_that(_stored(context), has_length(1))

        assert_that(repository.release(post_id, odin.id), is_(True))
        assert_that(_stored(context), is_(empty()))
        assert_that(repository.release(post_id, odin.id), is_(False))


def test_pruning_deletes_old_posts_in_batches_and_keeps_recent_ones():
    with given(_given("Odin")) as context:
        odin = context.agents["Odin"]
        now = datetime.now(UTC)
        for hours in (9, 8, 7):
            _insert(context, _post(odin, text=f"{hours} hours ago", created_at=now - timedelta(hours=hours)))
        _insert(context, _post(odin, text="recent", created_at=now - timedelta(hours=5)))
        repository = _repository(context)
        before = now - timedelta(hours=6)

        assert_that(repository.prune(before=before, batch_size=2), equal_to(2))
        assert_that([post.text for post in _stored(context)], equal_to(["7 hours ago", "recent"]))

        assert_that(repository.prune(before=before), equal_to(1))
        assert_that([post.text for post in _stored(context)], equal_to(["recent"]))


def test_a_post_cannot_pair_an_agent_with_another_organization():
    with given([*_given("Odin"), there_is_an_agent_in_another_org()]) as context:
        post = _post(context.agents["Odin"], agent_id=context.other_org_agent.id)

        assert_that(calling(_insert).with_args(context, post), raises(IntegrityError))


@pytest.fixture
def scratch_database(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"listen_in_post_{uuid7().hex}"
    target_url = source_url.set(database=database_name)
    admin_engine = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    monkeypatch.setenv("ALEMBIC_DB_URL", target_url.render_as_string(False))
    engine = create_engine(target_url)
    try:
        yield SimpleNamespace(config=Config(ALEMBIC_INI), engine=engine)
    finally:
        engine.dispose()
        with admin_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{database_name}" WITH (FORCE)'))
        admin_engine.dispose()


def test_the_migration_creates_the_table_and_removes_it_on_downgrade(scratch_database):
    command.upgrade(scratch_database.config, LISTEN_IN_POST_REVISION)
    assert_that(inspect(scratch_database.engine).has_table(TABLE), is_(True))

    command.downgrade(scratch_database.config, PREVIOUS_REVISION)
    assert_that(inspect(scratch_database.engine).has_table(TABLE), is_(False))


def test_the_migrated_table_matches_the_model():
    engine = create_engine(str(get_config().db_connection_url))
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
    engine.dispose()

    assert_that([difference for difference in differences if TABLE in repr(difference)], is_(empty()))
