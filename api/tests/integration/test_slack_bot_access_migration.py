"""The migrations that give Slack Connections Bot access, run against a database of its own."""

import json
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

PRE_MIGRATION_REVISION = "3022bd9fb384"
BOT_ACCESS_REVISION = "b7e4c19a2d58"
BEFORE_OPEN_REVISION = "e7193a28bf04"
OPEN_BY_DEFAULT_REVISION = "f4a61c8e27d3"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
LISTED = {"group_policy": "open", "allowed_bot_ids": ["U0BOT1"]}


@pytest.fixture
def database_before_bot_access(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"slack_bot_access_{uuid7().hex}"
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


def _agent(connection, organization_id, agent_type="hermes", parent_id=None):
    agent_id = uuid7()
    connection.execute(
        text(
            "INSERT INTO agent (id, created_at, updated_at, organization_id, name, litellm_key_encrypted, model,"
            " approval_mode, verbose_mode, status, agent_type, parent_agent_id, bot_slot)"
            " VALUES (:id, now(), now(), :organization_id, :name, '', '', 'auto', false,"
            " CAST('STOPPED' AS agentstatus), :agent_type, :parent_id, :bot_slot)"
        ),
        {
            "id": agent_id,
            "organization_id": organization_id,
            "name": f"Agent {agent_id.hex[:6]}",
            "agent_type": agent_type,
            "parent_id": parent_id,
            "bot_slot": 1 if parent_id else None,
        },
    )
    return agent_id


def _slack(connection, organization_id, agent_id, settings) -> None:
    connection.execute(
        text(
            "INSERT INTO communication_connection (id, created_at, updated_at, organization_id, agent_id,"
            " platform_key, display_name, schema_version, settings, credentials_encrypted)"
            " VALUES (:id, now(), now(), :organization_id, :agent_id, 'slack', 'Slack', 2, CAST(:settings AS json), '')"
        ),
        {"id": uuid7(), "organization_id": organization_id, "agent_id": agent_id, "settings": json.dumps(settings)},
    )


def _given_connections(database) -> dict[str, object]:
    organization_id = uuid7()
    with database.engine.begin() as connection:
        connection.execute(text("ALTER TABLE agent DROP CONSTRAINT ck_agent_template_pin_state"))
        connection.execute(
            text(
                "INSERT INTO organization (id, created_at, updated_at, name, llm_budget_usd, llm_budget_duration)"
                " VALUES (:id, now(), now(), 'Bot access', 100, '30d')"
            ),
            {"id": organization_id},
        )
        listed = _agent(connection, organization_id)
        unlisted = _agent(connection, organization_id)
        bot = _agent(connection, organization_id, parent_id=listed)
        _slack(connection, organization_id, listed, LISTED)
        _slack(connection, organization_id, unlisted, {"group_policy": "open"})
        _slack(connection, organization_id, bot, {"group_policy": "open"})
    return {"listed": listed, "unlisted": unlisted, "bot": bot}


def _settings(database) -> dict:
    with database.engine.connect() as connection:
        rows = connection.execute(text("SELECT agent_id, schema_version, settings FROM communication_connection")).all()
    return {agent_id: (version, settings) for agent_id, version, settings in rows}


def test_a_connection_with_bots_listed_gets_allowlist_and_the_rest_stay_off(database_before_bot_access):
    database = database_before_bot_access
    agents = _given_connections(database)

    command.upgrade(database.config, BOT_ACCESS_REVISION)

    settings = _settings(database)
    assert_that(settings[agents["listed"]], equal_to((3, {**LISTED, "bot_policy": "allowlist"})))
    assert_that(settings[agents["unlisted"]], equal_to((3, {"group_policy": "open"})))


def test_the_downgrade_keeps_a_list_only_where_the_previous_release_gates_it(database_before_bot_access):
    database = database_before_bot_access
    agents = _given_connections(database)
    command.upgrade(database.config, BOT_ACCESS_REVISION)
    with database.engine.begin() as connection:
        bot_access = {"group_policy": "open", "bot_policy": "allowlist", "allowed_bot_ids": ["U0BOT2"]}
        opened = {"group_policy": "open", "bot_policy": "open", "allowed_bot_ids": ["U0BOT3"]}
        for agent_id, value in ((agents["bot"], bot_access), (agents["unlisted"], opened)):
            connection.execute(
                text("UPDATE communication_connection SET settings = CAST(:settings AS json) WHERE agent_id = :id"),
                {"settings": json.dumps(value), "id": agent_id},
            )

    command.downgrade(database.config, PRE_MIGRATION_REVISION)

    settings = _settings(database)
    assert_that(settings[agents["listed"]], equal_to((2, LISTED)))
    assert_that(settings[agents["unlisted"]], equal_to((2, {"group_policy": "open"})))
    assert_that(settings[agents["bot"]], equal_to((2, {"group_policy": "open"})))


def _given_every_policy(database) -> dict[str, object]:
    agents = _given_connections(database)
    command.upgrade(database.config, BEFORE_OPEN_REVISION)
    with database.engine.begin() as connection:
        organization_id = connection.execute(text("SELECT id FROM organization")).scalar_one()
        for name, settings in (
            ("listed_without_policy", LISTED),
            ("off", {"bot_policy": "off"}),
            ("open", {"bot_policy": "open", "allowed_bot_ids": ["U0BOT3"]}),
            ("empty_allowlist", {"bot_policy": "allowlist"}),
        ):
            agents[name] = _agent(connection, organization_id)
            _slack(connection, organization_id, agents[name], settings)
        agents["discord"] = _agent(connection, organization_id)
        _slack(connection, organization_id, agents["discord"], {})
        connection.execute(
            text("UPDATE communication_connection SET platform_key = 'discord' WHERE agent_id = :id"),
            {"id": agents["discord"]},
        )
    return agents


def test_bot_access_opens_by_default_and_keeps_every_list_and_chosen_policy(database_before_bot_access):
    database = database_before_bot_access
    agents = _given_every_policy(database)

    command.upgrade(database.config, OPEN_BY_DEFAULT_REVISION)

    settings = {agent_id: value for agent_id, (_, value) in _settings(database).items()}
    assert_that(settings[agents["unlisted"]], equal_to({"group_policy": "open", "bot_policy": "open"}))
    assert_that(settings[agents["bot"]], equal_to({"group_policy": "open", "bot_policy": "open"}))
    assert_that(settings[agents["listed"]], equal_to({**LISTED, "bot_policy": "allowlist"}))
    assert_that(settings[agents["listed_without_policy"]], equal_to({**LISTED, "bot_policy": "allowlist"}))
    assert_that(settings[agents["off"]], equal_to({"bot_policy": "off"}))
    assert_that(settings[agents["open"]], equal_to({"bot_policy": "open", "allowed_bot_ids": ["U0BOT3"]}))
    assert_that(settings[agents["empty_allowlist"]], equal_to({"bot_policy": "allowlist"}))
    assert_that(settings[agents["discord"]], equal_to({}))


def test_the_open_default_downgrades_to_off_and_keeps_allowlists(database_before_bot_access):
    database = database_before_bot_access
    agents = _given_every_policy(database)
    command.upgrade(database.config, OPEN_BY_DEFAULT_REVISION)

    command.downgrade(database.config, BEFORE_OPEN_REVISION)

    settings = {agent_id: value for agent_id, (_, value) in _settings(database).items()}
    assert_that(settings[agents["unlisted"]], equal_to({"group_policy": "open"}))
    assert_that(settings[agents["off"]], equal_to({}))
    assert_that(settings[agents["listed"]], equal_to({**LISTED, "bot_policy": "allowlist"}))
