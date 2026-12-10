from pathlib import Path
from uuid import uuid7

import pytest
from alembic import command
from alembic.config import Config
from hamcrest import assert_that, equal_to, has_item, is_not
from sqlalchemy import create_engine, inspect, text

from api.tests.integration.test_rbac_schema import isolated_database  # noqa: F401

PRE_AUTH_MODE_REVISION = "a7c3e9f41b28"
AUTH_MODE_REVISION = "95f22af4c8b3"


def _config() -> Config:
    return Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))


def _insert_webhook(connection, name: str, auth_mode: str | None = None) -> None:
    # Webhook rows are the subject; their Agent and Organization are beside the point.
    columns = "id, created_at, updated_at, organization_id, agent_id, display_name, delivery_platform, "
    columns += "signing_secret_encrypted" + (", auth_mode" if auth_mode else "")
    values = ":id, now(), now(), :organization_id, :agent_id, :name, 'slack', 'ciphertext'"
    values += ", :auth_mode" if auth_mode else ""
    connection.execute(
        text(f"INSERT INTO agent_webhook ({columns}) VALUES ({values})"),
        {"id": uuid7(), "organization_id": uuid7(), "agent_id": uuid7(), "name": name, "auth_mode": auth_mode},
    )


def _drop_agent_foreign_key(connection) -> None:
    connection.execute(text("ALTER TABLE agent_webhook DROP CONSTRAINT fk_agent_webhook_agent_organization"))


def test_existing_webhooks_become_signed(isolated_database):  # noqa: F811
    config = _config()
    command.upgrade(config, PRE_AUTH_MODE_REVISION)
    engine = create_engine(isolated_database)
    with engine.begin() as connection:
        _drop_agent_foreign_key(connection)
        _insert_webhook(connection, "CI pipeline")

    command.upgrade(config, AUTH_MODE_REVISION)

    with engine.connect() as connection:
        modes = connection.execute(text("SELECT auth_mode FROM agent_webhook")).scalars().all()
    assert_that(modes, equal_to(["signed"]))
    engine.dispose()


def test_the_database_refuses_an_unknown_auth_mode(isolated_database):  # noqa: F811
    config = _config()
    command.upgrade(config, AUTH_MODE_REVISION)
    engine = create_engine(isolated_database)
    with engine.begin() as connection:
        _drop_agent_foreign_key(connection)
    with pytest.raises(Exception, match="ck_agent_webhook_auth_mode"), engine.begin() as connection:
        _insert_webhook(connection, "Bad", auth_mode="basic")
    engine.dispose()


def test_downgrade_refuses_while_token_webhooks_exist(isolated_database):  # noqa: F811
    config = _config()
    command.upgrade(config, AUTH_MODE_REVISION)
    engine = create_engine(isolated_database)
    with engine.begin() as connection:
        _drop_agent_foreign_key(connection)
        _insert_webhook(connection, "Jira", auth_mode="token")
        _insert_webhook(connection, "CI pipeline", auth_mode="signed")

    with pytest.raises(RuntimeError, match="Token-authenticated Agent Webhooks exist"):
        command.downgrade(config, PRE_AUTH_MODE_REVISION)
    columns = [column["name"] for column in inspect(engine).get_columns("agent_webhook")]
    assert_that(columns, has_item("auth_mode"))

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM agent_webhook WHERE auth_mode = 'token'"))
    command.downgrade(config, PRE_AUTH_MODE_REVISION)

    columns = [column["name"] for column in inspect(engine).get_columns("agent_webhook")]
    assert_that(columns, is_not(has_item("auth_mode")))
    engine.dispose()


OPTIONAL_DELIVERY_REVISION = "674049c8fbbd"


def test_downgrade_refuses_while_no_post_webhooks_exist(isolated_database):  # noqa: F811
    config = _config()
    command.upgrade(config, OPTIONAL_DELIVERY_REVISION)
    engine = create_engine(isolated_database)
    with engine.begin() as connection:
        _drop_agent_foreign_key(connection)
        _insert_webhook(connection, "CI pipeline")
        connection.execute(
            text(
                "INSERT INTO agent_webhook (id, created_at, updated_at, organization_id, agent_id, display_name, "
                "delivery_platform, signing_secret_encrypted) "
                "VALUES (:id, now(), now(), :organization_id, :agent_id, 'Jira', NULL, 'ciphertext')"
            ),
            {"id": uuid7(), "organization_id": uuid7(), "agent_id": uuid7()},
        )

    with pytest.raises(RuntimeError, match='"No channel post" exist'):
        command.downgrade(config, AUTH_MODE_REVISION)

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM agent_webhook WHERE delivery_platform IS NULL"))
    command.downgrade(config, AUTH_MODE_REVISION)

    columns = {column["name"]: column for column in inspect(engine).get_columns("agent_webhook")}
    assert_that(columns["delivery_platform"]["nullable"], equal_to(False))
    engine.dispose()
