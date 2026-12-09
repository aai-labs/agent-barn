"""The migration that lets Organizations turn on an Agent's browser, run against a database of its own."""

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

PRE_MIGRATION_REVISION = "b6e1d4a8c372"
AGENT_BROWSER_REVISION = "3d87eabae790"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture
def database_before_agent_browser(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"agent_browser_{uuid7().hex}"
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


def _browser_columns(engine) -> dict[str, dict]:
    return {
        column["name"]: column
        for column in inspect(engine).get_columns("agent")
        if column["name"] in {"browser_enabled", "running_browser"}
    }


def _permission_count(engine) -> int:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT count(*) FROM permissions WHERE key = 'agent.browser.manage'")
        ).scalar_one()


def test_existing_agents_have_browser_off_and_the_permission_exists(database_before_agent_browser):
    database = database_before_agent_browser
    organization_id = uuid7()
    with database.engine.begin() as connection:
        # A Template pin is beside the point here.
        connection.execute(text("ALTER TABLE agent DROP CONSTRAINT ck_agent_template_pin_state"))
        connection.execute(
            text(
                "INSERT INTO organization (id, created_at, updated_at, name, llm_budget_usd, llm_budget_duration)"
                " VALUES (:id, now(), now(), 'Browser', 100, '30d')"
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

    command.upgrade(database.config, AGENT_BROWSER_REVISION)

    columns = _browser_columns(database.engine)
    assert_that(list(columns), contains_inanyorder("browser_enabled", "running_browser"))
    assert_that(columns["browser_enabled"], has_entries(nullable=False))
    assert_that(columns["running_browser"], has_entries(nullable=True))
    with database.engine.connect() as connection:
        rows = connection.execute(text("SELECT browser_enabled, running_browser FROM agent")).all()
    # Off, and nothing pending for the Agent already running.
    assert_that([tuple(row) for row in rows], equal_to([(False, None)]))
    assert_that(_permission_count(database.engine), equal_to(1))


def test_the_migration_downgrades_cleanly(database_before_agent_browser):
    database = database_before_agent_browser
    command.upgrade(database.config, AGENT_BROWSER_REVISION)

    command.downgrade(database.config, PRE_MIGRATION_REVISION)

    assert_that(_browser_columns(database.engine), equal_to({}))
    assert_that(_permission_count(database.engine), equal_to(0))
