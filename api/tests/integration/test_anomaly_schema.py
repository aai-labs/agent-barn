"""AF-453 anomaly detection tables: the migration round-trips and seeds its Permissions,
the schema matches the models, and the database keeps every row inside its Agent's
Organization and at most one ongoing Anomaly per Agent, signal and subject."""

import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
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
from sqlmodel import Session, SQLModel, func, select

from api.core.config import get_config
from api.domains.anomalies.models import ActivityKind, AgentAnomaly, AgentAnomalyOverride, AnomalySignal
from api.domains.rbac.catalog import PERMISSION_ID_BY_KEY, PermissionKey
from api.tests.core.givenpy import given, then, when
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

PRE_AF453_REVISION = "b7e2c41d9a63"
AF453_REVISION = "92996d692c89"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
AF453_TABLES = {
    "organization_anomaly_settings",
    "agent_anomaly_override",
    "agent_activity_seen",
    "agent_anomaly_state",
    "agent_anomaly",
}
# AF-464: who was already emailed for an alert delivery.
AF464_TABLES = {"anomaly_alert_email_receipt"}
AF464_REVISION = "2180817c8927"
PRE_AF464_REVISION = "e5cf3c9a7c31"
# AF-464: whether an Organization emails its alerts.
AF464_ALERTS_REVISION = "4010f1f2d1f1"
# AF-464: when a check finished trying to classify each Anomaly.
AF464_ATTEMPTED_REVISION = "6ca28643a235"
# AF-464: the check that started each Anomaly.
AF464_CHECK_REVISION = "ccf1daffb6a9"
# AF-465: acknowledging and resolving flagged activity.
AF465_REVIEW_REVISION = "fb090be5dbcb"
PRE_AF465_REVISION = "870d30e44441"
AF465_REVIEW_COLUMNS = {
    "acknowledged_at",
    "acknowledged_by_user_id",
    "acknowledged_by_display",
    "acknowledgement_note",
    "resolved_at",
    "resolved_by_user_id",
    "resolved_by_display",
    "resolution_outcome",
    "resolution_note",
}
# AF-499: the decision model reviewing every tool call and message.
AF499_REVIEW_REVISION = "c5a1e7d3b9f2"
PRE_AF499_REVISION = "5c2e8f1a7d34"
AF499_ANOMALY_COLUMNS = {"activity_kind", "activity_id", "activity_excerpt"}
AF499_STATE_COLUMNS = {
    "tool_calls_reviewed_through",
    "tool_calls_reviewed_through_id",
    "messages_reviewed_through",
    "messages_reviewed_through_id",
    "tool_calls_awaiting_result",
}
AF453_PERMISSIONS = (PermissionKey.ANOMALY_READ, PermissionKey.ANOMALY_MANAGE)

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
    database_name = f"af453_{uuid7().hex}"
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
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{database_name}' AND pid <> pg_backend_pid()"
                )
            )
            connection.execute(text(f'DROP DATABASE "{database_name}"'))
        admin_engine.dispose()


def _anomaly_tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names()) & AF453_TABLES


def _seeded_permissions(engine) -> set[str]:
    ids = [PERMISSION_ID_BY_KEY[key] for key in AF453_PERMISSIONS]
    with engine.connect() as connection:
        return set(
            connection.execute(text("SELECT key FROM permissions WHERE id = ANY(:ids)").bindparams(ids=ids)).scalars()
        )


def test_the_migration_creates_the_tables_and_permissions_and_removes_them_on_downgrade(scratch_database):
    command.upgrade(scratch_database.config, AF453_REVISION)
    assert_that(
        (_anomaly_tables(scratch_database.engine), _seeded_permissions(scratch_database.engine)),
        equal_to((AF453_TABLES, {"anomaly.read", "anomaly.manage"})),
    )

    command.downgrade(scratch_database.config, PRE_AF453_REVISION)
    scratch_database.engine.dispose()
    assert_that(
        (_anomaly_tables(scratch_database.engine), _seeded_permissions(scratch_database.engine)),
        equal_to((set(), set())),
    )

    command.upgrade(scratch_database.config, AF453_REVISION)
    scratch_database.engine.dispose()
    assert_that(_anomaly_tables(scratch_database.engine), equal_to(AF453_TABLES))


def test_the_migrated_schema_matches_the_anomaly_models():
    engine = create_engine(str(get_config().db_connection_url))
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
    ours = [diff for diff in differences if any(table in repr(diff) for table in AF453_TABLES | AF464_TABLES)]

    assert_that(ours, equal_to([]))


def _insert(context, row) -> None:
    with Session(context.postgres_delegate.engine) as session:
        session.add(row)
        session.commit()


def _anomaly(context, *, agent_id=None, organization_id=None, ended_at=None) -> AgentAnomaly:
    now = datetime.now(UTC)
    return AgentAnomaly(
        organization_id=organization_id or context.organization.id,
        agent_id=agent_id or context.agent.id,
        signal=AnomalySignal.TOOL_CALLS_PER_HOUR.value,
        observed_value=400,
        usual_value=100,
        threshold=150,
        started_at=now,
        last_observed_at=now,
        ended_at=ended_at,
    )


def test_an_override_cannot_pair_an_agent_with_another_organization():
    with given([*_GIVEN, there_is_an_agent_in_another_org()]) as context:
        with when("an override names this Organization but the other Organization's Agent"):
            override = AgentAnomalyOverride(
                organization_id=context.organization.id, agent_id=context.other_org_agent.id
            )

            with then("the database rejects it"):
                assert_that(calling(_insert).with_args(context, override), raises(IntegrityError))


def test_an_anomaly_cannot_pair_an_agent_with_another_organization():
    with given([*_GIVEN, there_is_an_agent_in_another_org()]) as context:
        anomaly = _anomaly(context, agent_id=context.other_org_agent.id)

        assert_that(calling(_insert).with_args(context, anomaly), raises(IntegrityError))


def test_an_agent_has_at_most_one_ongoing_anomaly_per_signal_and_subject():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _insert(context, _anomaly(context))

        assert_that(calling(_insert).with_args(context, _anomaly(context)), raises(IntegrityError))


def test_ended_anomalies_do_not_block_a_new_ongoing_one():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _insert(context, _anomaly(context, ended_at=datetime.now(UTC)))

        with when("the same signal deviates again"):
            _insert(context, _anomaly(context))

        with then("both are kept"):
            with Session(context.postgres_delegate.engine) as session:
                count = session.exec(select(func.count()).select_from(AgentAnomaly)).one()
            assert_that(count, equal_to(2))


def test_a_hard_cap_must_be_positive():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        override = AgentAnomalyOverride(
            organization_id=context.organization.id, agent_id=context.agent.id, max_llm_calls_per_hour=0
        )

        assert_that(calling(_insert).with_args(context, override), raises(IntegrityError))


@pytest.mark.parametrize(
    "outcome", [pytest.param("FINE", id="unknown outcome"), pytest.param(None, id="resolved without an outcome")]
)
def test_a_resolution_has_a_known_outcome(outcome):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        anomaly = _anomaly(context)
        anomaly.resolution_outcome = outcome
        anomaly.resolved_at = datetime.now(UTC)

        assert_that(calling(_insert).with_args(context, anomaly), raises(IntegrityError))


def test_the_review_migration_adds_its_columns_and_removes_them_on_downgrade(scratch_database):
    def review_columns() -> set[str]:
        scratch_database.engine.dispose()
        names = {column["name"] for column in inspect(scratch_database.engine).get_columns("agent_anomaly")}
        return names & AF465_REVIEW_COLUMNS

    command.upgrade(scratch_database.config, AF465_REVIEW_REVISION)
    assert_that(review_columns(), equal_to(AF465_REVIEW_COLUMNS))

    command.downgrade(scratch_database.config, PRE_AF465_REVISION)
    assert_that(review_columns(), equal_to(set()))


def test_the_alert_receipt_migration_creates_its_table_and_removes_it_on_downgrade(scratch_database):
    def tables() -> set[str]:
        scratch_database.engine.dispose()
        return set(inspect(scratch_database.engine).get_table_names()) & AF464_TABLES

    command.upgrade(scratch_database.config, AF464_REVISION)
    assert_that(tables(), equal_to(AF464_TABLES))

    command.downgrade(scratch_database.config, PRE_AF464_REVISION)
    assert_that(tables(), equal_to(set()))


def test_the_alerts_migration_keeps_existing_organizations_alerted_and_removes_it_on_downgrade(scratch_database):
    def alerts_column() -> list[dict]:
        scratch_database.engine.dispose()
        columns = inspect(scratch_database.engine).get_columns("organization_anomaly_settings")
        return [column for column in columns if column["name"] == "alerts_enabled"]

    command.upgrade(scratch_database.config, AF464_ALERTS_REVISION)
    (column,) = alerts_column()
    assert_that(column["default"], equal_to("true"))

    command.downgrade(scratch_database.config, AF464_REVISION)
    assert_that(alerts_column(), equal_to([]))


def test_the_classification_attempt_migration_adds_its_column_and_removes_it_on_downgrade(scratch_database):
    def attempted_column() -> list[dict]:
        scratch_database.engine.dispose()
        columns = inspect(scratch_database.engine).get_columns("agent_anomaly")
        return [column for column in columns if column["name"] == "classification_attempted_at"]

    command.upgrade(scratch_database.config, AF464_ATTEMPTED_REVISION)
    (column,) = attempted_column()
    assert_that(column["nullable"], equal_to(True))

    command.downgrade(scratch_database.config, AF464_ALERTS_REVISION)
    assert_that(attempted_column(), equal_to([]))


def test_the_check_migration_adds_its_indexed_column_and_removes_it_on_downgrade(scratch_database):
    def check_column() -> tuple[list[dict], list[str]]:
        scratch_database.engine.dispose()
        inspector = inspect(scratch_database.engine)
        columns = [column for column in inspector.get_columns("agent_anomaly") if column["name"] == "check_id"]
        indexes = [
            index["name"]
            for index in inspector.get_indexes("agent_anomaly")
            if index["name"] == "ix_agent_anomaly_check_id"
        ]
        return columns, indexes

    command.upgrade(scratch_database.config, AF464_CHECK_REVISION)
    columns, indexes = check_column()
    assert_that((len(columns), indexes), equal_to((1, ["ix_agent_anomaly_check_id"])))

    command.downgrade(scratch_database.config, AF464_ATTEMPTED_REVISION)
    assert_that(check_column(), equal_to(([], [])))


def _risky_activity(context, **fields) -> AgentAnomaly:
    anomaly = _anomaly(context, ended_at=datetime.now(UTC))
    anomaly.signal = AnomalySignal.RISKY_ACTIVITY.value
    anomaly.subject = "exec"
    for name, value in fields.items():
        setattr(anomaly, name, value)
    return anomaly


def test_risky_activity_records_what_was_flagged():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        anomaly = _risky_activity(
            context,
            activity_kind=ActivityKind.TOOL_CALL.value,
            activity_id=uuid7(),
            activity_excerpt="rm -rf /data",
        )

        _insert(context, anomaly)


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({}, id="risky activity without what was flagged"),
        pytest.param({"activity_kind": "EMAIL", "activity_id": uuid7(), "activity_excerpt": "x"}, id="unknown kind"),
        pytest.param({"activity_kind": ActivityKind.TOOL_CALL.value, "activity_excerpt": "x"}, id="no id"),
        pytest.param({"activity_kind": ActivityKind.TOOL_CALL.value, "activity_id": uuid7()}, id="no excerpt"),
    ],
)
def test_risky_activity_must_say_what_was_flagged(fields):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        assert_that(calling(_insert).with_args(context, _risky_activity(context, **fields)), raises(IntegrityError))


def test_other_signals_do_not_name_an_activity():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        anomaly = _anomaly(context)
        anomaly.activity_kind = ActivityKind.TOOL_CALL.value
        anomaly.activity_id = uuid7()
        anomaly.activity_excerpt = "rm -rf /data"

        assert_that(calling(_insert).with_args(context, anomaly), raises(IntegrityError))


def test_the_activity_review_migration_adds_its_columns_and_removes_them_on_downgrade(scratch_database):
    def columns(table: str, wanted: set[str]) -> set[str]:
        scratch_database.engine.dispose()
        return {column["name"] for column in inspect(scratch_database.engine).get_columns(table)} & wanted

    command.upgrade(scratch_database.config, AF499_REVIEW_REVISION)
    assert_that(
        (columns("agent_anomaly", AF499_ANOMALY_COLUMNS), columns("agent_anomaly_state", AF499_STATE_COLUMNS)),
        equal_to((AF499_ANOMALY_COLUMNS, AF499_STATE_COLUMNS)),
    )

    command.downgrade(scratch_database.config, PRE_AF499_REVISION)
    assert_that(
        (columns("agent_anomaly", AF499_ANOMALY_COLUMNS), columns("agent_anomaly_state", AF499_STATE_COLUMNS)),
        equal_to((set(), set())),
    )
