"""The migration that records what OpenClaw Agents did before they had approval modes."""

import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid7

import pytest
from alembic import command
from alembic.config import Config
from hamcrest import assert_that, equal_to
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

PRE_MIGRATION_REVISION = "b7d2e4f9a136"
APPROVALS_REVISION = "c5e81f3a7d42"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture
def database_before_openclaw_approvals(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"openclaw_approvals_{uuid7().hex}"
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


def _agent(connection, organization_id, agent_type, approval_mode, parent_id=None):
    agent_id = uuid7()
    connection.execute(
        text(
            "INSERT INTO agent (id, created_at, updated_at, organization_id, name, litellm_key_encrypted, model,"
            " approval_mode, verbose_mode, status, agent_type, parent_agent_id, bot_slot)"
            " VALUES (:id, now(), now(), :organization_id, :name, '', '', :approval_mode, false,"
            " CAST('STOPPED' AS agentstatus), :agent_type, :parent_id, :bot_slot)"
        ),
        {
            "id": agent_id,
            "organization_id": organization_id,
            "name": f"Agent {agent_id.hex[:6]}",
            "agent_type": agent_type,
            "approval_mode": approval_mode,
            "parent_id": parent_id,
            "bot_slot": 1 if parent_id else None,
        },
    )
    return agent_id


def _given_agents(database) -> dict[str, object]:
    organization_id = uuid7()
    with database.engine.begin() as connection:
        connection.execute(text("ALTER TABLE agent DROP CONSTRAINT ck_agent_template_pin_state"))
        connection.execute(
            text(
                "INSERT INTO organization (id, created_at, updated_at, name, llm_budget_usd, llm_budget_duration)"
                " VALUES (:id, now(), now(), 'Approvals', 100, '30d')"
            ),
            {"id": organization_id},
        )
        openclaw = _agent(connection, organization_id, "openclaw", "auto")
        return {
            "openclaw": openclaw,
            "openclaw_bot": _agent(connection, organization_id, "openclaw", "auto", parent_id=openclaw),
            "hermes_auto": _agent(connection, organization_id, "hermes", "auto"),
            "hermes_manual": _agent(connection, organization_id, "hermes", "manual"),
        }


def _modes(database, agents) -> dict[str, str]:
    with database.engine.connect() as connection:
        rows = connection.execute(text("SELECT id, approval_mode FROM agent")).all()
    stored = {agent_id: mode for agent_id, mode in rows}
    return {name: stored[agent_id] for name, agent_id in agents.items()}


def test_openclaw_agents_become_off_and_hermes_agents_keep_their_mode(database_before_openclaw_approvals):
    database = database_before_openclaw_approvals
    agents = _given_agents(database)
    before = _modes(database, agents)

    command.upgrade(database.config, APPROVALS_REVISION)
    assert_that(_modes(database, agents), equal_to({**before, "openclaw": "off", "openclaw_bot": "off"}))

    command.downgrade(database.config, PRE_MIGRATION_REVISION)
    assert_that(_modes(database, agents), equal_to(before))
