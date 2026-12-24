"""The migration that lets Organizations limit an Agent's listen-in tools, run against a database of its own."""

import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid7

import pytest
from alembic import command
from alembic.config import Config
from hamcrest import assert_that, contains_inanyorder, equal_to, has_entries
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

PRE_MIGRATION_REVISION = "6e64d8c7b7d7"
LISTEN_IN_TOOLS_REVISION = "3022bd9fb384"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture
def database_before_listen_in_tools(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"listen_in_tools_{uuid7().hex}"
    admin_engine = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database_name}"'))

    target_url = source_url.set(database=database_name)
    monkeypatch.setenv("ALEMBIC_DB_URL", target_url.render_as_string(False))
    config = Config(ALEMBIC_INI)
    command.upgrade(config, PRE_MIGRATION_REVISION)
    engine = create_engine(target_url)
    try:
        yield SimpleNamespace(config=config, engine=engine)
    finally:
        engine.dispose()
        with admin_engine.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                    " WHERE datname = :database_name AND pid <> pg_backend_pid()"
                ),
                {"database_name": database_name},
            )
            connection.execute(text(f'DROP DATABASE "{database_name}"'))
        admin_engine.dispose()


def _columns(engine) -> dict[str, dict]:
    return {
        column["name"]: column
        for column in inspect(engine).get_columns("agent")
        if column["name"] in {"listen_in_allowed_tools", "running_listen_in_tools"}
    }


def _permission_count(engine) -> int:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT count(*) FROM permissions WHERE key = 'agent.listen_in.manage'")
        ).scalar_one()


def test_existing_agents_may_use_every_tool_and_the_permission_exists(database_before_listen_in_tools):
    database = database_before_listen_in_tools
    organization_id = uuid7()
    with database.engine.begin() as connection:
        # A Template pin is beside the point here.
        connection.execute(text("ALTER TABLE agent DROP CONSTRAINT ck_agent_template_pin_state"))
        connection.execute(
            text(
                "INSERT INTO organization (id, created_at, updated_at, name, llm_budget_usd, llm_budget_duration)"
                " VALUES (:id, now(), now(), 'Listen-in', 100, '30d')"
            ),
            {"id": organization_id},
        )
        connection.execute(
            text(
                "INSERT INTO agent (id, created_at, updated_at, organization_id, name, litellm_key_encrypted, model,"
                " approval_mode, verbose_mode, status)"
                " VALUES (:id, now(), now(), :organization_id, 'Running', '', '', 'auto', false,"
                " CAST('RUNNING' AS agentstatus))"
            ),
            {"id": uuid7(), "organization_id": organization_id},
        )

    command.upgrade(database.config, LISTEN_IN_TOOLS_REVISION)

    columns = _columns(database.engine)
    assert_that(list(columns), contains_inanyorder("listen_in_allowed_tools", "running_listen_in_tools"))
    assert_that(columns["listen_in_allowed_tools"], has_entries(nullable=True))
    assert_that(columns["running_listen_in_tools"], has_entries(nullable=True))
    with database.engine.connect() as connection:
        rows = connection.execute(text("SELECT listen_in_allowed_tools, running_listen_in_tools FROM agent")).all()
    # Every tool, and nothing pending for the Agent already running.
    assert_that([tuple(row) for row in rows], equal_to([(None, None)]))
    assert_that(_permission_count(database.engine), equal_to(1))


def test_the_migration_downgrades_cleanly(database_before_listen_in_tools):
    database = database_before_listen_in_tools
    command.upgrade(database.config, LISTEN_IN_TOOLS_REVISION)

    command.downgrade(database.config, PRE_MIGRATION_REVISION)

    assert_that(_columns(database.engine), equal_to({}))
    assert_that(_permission_count(database.engine), equal_to(0))
