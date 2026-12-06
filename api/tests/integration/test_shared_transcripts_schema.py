"""The Shared Transcripts migration matches its models and downgrades cleanly."""

import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid7

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from hamcrest import assert_that, equal_to
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlmodel import SQLModel

import api.domains.shared_transcripts.models  # noqa: F401
from api.core.config import get_config
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector
from api.tests.steps.database import database_repo_is_ready

REVISION = "b3f1c7a2d940"
PREVIOUS_REVISION = "58be5b1ae52e"
TABLES = {"shared_transcript", "shared_transcript_message"}
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture
def scratch_database(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"shared_transcripts_{uuid7().hex}"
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


def _tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names()) & TABLES


def test_the_migrated_schema_matches_the_models():
    with given([prepare_injector(), database_repo_is_ready()]):
        engine = create_engine(str(get_config().db_connection_url))
        with engine.connect() as connection:
            differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
        assert_that([diff for diff in differences if any(table in repr(diff) for table in TABLES)], equal_to([]))


def test_the_migration_creates_the_tables_and_removes_them_on_downgrade(scratch_database):
    command.upgrade(scratch_database.config, REVISION)
    assert_that(_tables(scratch_database.engine), equal_to(TABLES))

    command.downgrade(scratch_database.config, PREVIOUS_REVISION)
    scratch_database.engine.dispose()
    assert_that(_tables(scratch_database.engine), equal_to(set()))
