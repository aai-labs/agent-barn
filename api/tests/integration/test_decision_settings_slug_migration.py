"""The migration that stores the chosen decision model as a slug, run against a database of its own."""

import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid7

import pytest
from alembic import command
from alembic.config import Config
from hamcrest import assert_that, calling, equal_to, raises
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BEFORE_REVISION = "d6d200ac64d0"
SLUG_REVISION = "870d30e44441"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
SLUGS = {"jev": "openrouter/typesafe/jev-1.14", "openai": "openrouter/openai/gpt-6-luna-decisions"}
CUSTOM_MODELS = (
    '{"fast": "openrouter/openai/gpt-6-luna-decisions", "jev": "openrouter/typesafe/jev-1.15",'
    ' "openrouter/fast": "openrouter/typesafe/jev-1.15"}'
)


@pytest.fixture
def database_before_slugs(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"decision_slugs_{uuid7().hex}"
    admin_engine = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database_name}"'))

    target_url = source_url.set(database=database_name)
    monkeypatch.setenv("ALEMBIC_DB_URL", target_url.render_as_string(False))
    config = Config(ALEMBIC_INI)
    command.upgrade(config, BEFORE_REVISION)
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


def _choose(database, model: str) -> None:
    with database.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO platform_decision_settings (id, model, updated_at) VALUES (1, :model, now())"
                " ON CONFLICT (id) DO UPDATE SET model = :model"
            ),
            {"model": model},
        )


def _chosen(database) -> str:
    with database.engine.connect() as connection:
        return connection.execute(text("SELECT model FROM platform_decision_settings WHERE id = 1")).scalar_one()


@pytest.mark.parametrize("name", list(SLUGS))
def test_a_chosen_name_becomes_its_slug(database_before_slugs, name):
    database = database_before_slugs
    _choose(database, name)

    command.upgrade(database.config, SLUG_REVISION)

    assert_that(_chosen(database), equal_to(SLUGS[name]))


@pytest.mark.parametrize("name", list(SLUGS))
def test_the_downgrade_turns_the_slug_back_into_its_name(database_before_slugs, name):
    database = database_before_slugs
    _choose(database, name)
    command.upgrade(database.config, SLUG_REVISION)

    command.downgrade(database.config, BEFORE_REVISION)

    assert_that(_chosen(database), equal_to(name))


def test_the_downgrade_turns_any_other_slug_into_the_default_name(database_before_slugs):
    database = database_before_slugs
    command.upgrade(database.config, SLUG_REVISION)
    _choose(database, "openai/gpt-6-luna")

    command.downgrade(database.config, BEFORE_REVISION)

    assert_that(_chosen(database), equal_to("jev"))


@pytest.mark.parametrize(
    "name,slug",
    [
        ("fast", "openrouter/openai/gpt-6-luna-decisions"),
        ("jev", "openrouter/typesafe/jev-1.15"),
        ("openrouter/fast", "openrouter/typesafe/jev-1.15"),
    ],
)
def test_a_name_the_deployment_mapped_becomes_its_mapped_slug(database_before_slugs, monkeypatch, name, slug):
    database = database_before_slugs
    _choose(database, name)
    monkeypatch.setenv("DECISION_MODELS", CUSTOM_MODELS)

    command.upgrade(database.config, SLUG_REVISION)

    assert_that(_chosen(database), equal_to(slug))


@pytest.mark.parametrize("name", ["fast", "openrouter/fast"])
def test_a_name_no_mapping_knows_stops_the_upgrade_and_keeps_the_choice(database_before_slugs, monkeypatch, name):
    database = database_before_slugs
    _choose(database, name)
    monkeypatch.delenv("DECISION_MODELS", raising=False)

    assert_that(calling(command.upgrade).with_args(database.config, SLUG_REVISION), raises(RuntimeError, name))

    assert_that(_chosen(database), equal_to(name))


def test_the_downgrade_turns_a_mapped_slug_back_into_the_deployments_name(database_before_slugs, monkeypatch):
    database = database_before_slugs
    monkeypatch.setenv("DECISION_MODELS", CUSTOM_MODELS)
    _choose(database, "fast")
    command.upgrade(database.config, SLUG_REVISION)

    command.downgrade(database.config, BEFORE_REVISION)

    assert_that(_chosen(database), equal_to("fast"))
