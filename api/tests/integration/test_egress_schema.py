import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid7

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from hamcrest import assert_that, calling, equal_to, raises
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel

from api.core.config import get_config
from api.domains.egress.models import (
    AgentEgressDestination,
    AgentEgressToken,
    EgressOutcome,
    EgressRoute,
    NetworkAccessMode,
    OrganizationEgressSettings,
)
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

PRE_EGRESS_REVISION = "aeea5171eb63"
EGRESS_REVISION = "88372a0a92ba"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
EGRESS_TABLES = {"organization_egress_settings", "agent_egress_token", "agent_egress_destination"}
HOUR = datetime(2026, 12, 29, 12, tzinfo=UTC)

_GIVEN = [
    set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization(),
]


@pytest.fixture
def scratch_database(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"egress_{uuid7().hex}"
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


def _egress_tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names()) & EGRESS_TABLES


def _insert(context, row) -> None:
    with Session(context.postgres_delegate.engine) as session:
        session.add(row)
        session.commit()


def _token(context, **changes) -> AgentEgressToken:
    values: dict[str, Any] = {
        "organization_id": context.organization.id,
        "agent_id": context.agent.id,
        "token_hash": uuid7().hex,
        "generation": uuid7(),
        "mode": NetworkAccessMode.WATCH.value,
    }
    return AgentEgressToken(**(values | changes))


def _destination(context, **changes) -> AgentEgressDestination:
    values: dict[str, Any] = {
        "organization_id": context.organization.id,
        "agent_id": context.agent.id,
        "host": "api.github.com",
        "route": EgressRoute.PROXY.value,
        "outcome": EgressOutcome.ALLOWED.value,
        "hour": HOUR,
        "connections": 1,
        "first_seen_at": HOUR,
        "last_seen_at": HOUR,
    }
    return AgentEgressDestination(**(values | changes))


def test_the_migration_creates_the_tables_and_removes_them_on_downgrade(scratch_database):
    command.upgrade(scratch_database.config, EGRESS_REVISION)
    assert_that(_egress_tables(scratch_database.engine), equal_to(EGRESS_TABLES))

    command.downgrade(scratch_database.config, PRE_EGRESS_REVISION)
    assert_that(_egress_tables(scratch_database.engine), equal_to(set()))


def test_the_migrated_schema_matches_the_models():
    engine = create_engine(str(get_config().db_connection_url))
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
    engine.dispose()

    ours = [diff for diff in differences if any(table in repr(diff) for table in EGRESS_TABLES)]
    assert_that(ours, equal_to([]))


@pytest.mark.parametrize("build", [_token, _destination])
def test_a_row_cannot_pair_an_agent_with_another_organization(build):
    with given([*_GIVEN, there_is_an_agent(), there_is_an_agent_in_another_org()]) as context:
        row = build(context, agent_id=context.other_org_agent.id)

        assert_that(calling(_insert).with_args(context, row), raises(IntegrityError))


def test_an_organization_has_one_mode_and_only_a_known_one():
    with given(_GIVEN) as context:
        organization_id = context.organization.id
        unknown = OrganizationEgressSettings(organization_id=organization_id, mode="UNKNOWN")
        assert_that(calling(_insert).with_args(context, unknown), raises(IntegrityError))

        _insert(context, OrganizationEgressSettings(organization_id=organization_id, mode=NetworkAccessMode.WATCH))
        second = OrganizationEgressSettings(organization_id=organization_id, mode=NetworkAccessMode.OFF)
        assert_that(calling(_insert).with_args(context, second), raises(IntegrityError))


def test_an_agent_has_one_token():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _insert(context, _token(context))

        assert_that(calling(_insert).with_args(context, _token(context)), raises(IntegrityError))


def test_an_hour_holds_one_row_per_host_and_outcome_even_without_a_provider():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _insert(context, _destination(context))
        _insert(context, _destination(context, outcome=EgressOutcome.REFUSED.value))
        _insert(context, _destination(context, provider="github", route=EgressRoute.GATEWAY.value))

        assert_that(calling(_insert).with_args(context, _destination(context)), raises(IntegrityError))
