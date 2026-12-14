"""The one-time backfill that requests storage for Agents created before it was automatic."""

import importlib
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid7

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from hamcrest import assert_that, empty, equal_to, has_entries, has_length, is_, none, not_none
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlmodel import Session, select

from api.core.config import Config as AppConfig
from api.core.config import get_config
from api.domains.artifacts.buckets import ArtifactBucketRepository, bucket_name
from api.domains.artifacts.models import ArtifactBucket
from api.domains.artifacts.provisioning import ArtifactBucketProvisioner
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import set_env_variable
from api.tests.integration.test_artifacts import publish, storage  # noqa: F401
from api.tests.integration.test_workflows import _GIVEN
from api.tests.steps.agent import TEST_ENCRYPTION_KEY

PRE_MIGRATION_REVISION = "c4b2e7f19d30"
BACKFILL_REVISION = "e7a3c9b1d5f2"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture
def database_before_backfill(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"artifact_storage_backfill_{uuid7().hex}"
    admin_engine = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database_name}"'))

    target_url = source_url.set(database=database_name)
    monkeypatch.setenv("ALEMBIC_DB_URL", target_url.render_as_string(False))
    monkeypatch.setenv("AGENT_TOKEN_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    # The Helm migration Job is never given the storage endpoint.
    monkeypatch.setenv("ARTIFACT_S3_ENDPOINT_URL", "")
    get_config.cache_clear()
    config = Config(ALEMBIC_INI)
    command.upgrade(config, PRE_MIGRATION_REVISION)
    engine = create_engine(target_url)
    organization_id = uuid7()
    with engine.begin() as connection:
        # A Template pin is beside the point here, and only a live Agent needs one.
        connection.execute(text("ALTER TABLE agent DROP CONSTRAINT ck_agent_template_pin_state"))
        connection.execute(
            text(
                "INSERT INTO organization (id, created_at, updated_at, name, llm_budget_usd, llm_budget_duration)"
                " VALUES (:id, now(), now(), 'Backfill', 100, '30d')"
            ),
            {"id": organization_id},
        )
    try:
        yield SimpleNamespace(config=config, engine=engine, organization_id=organization_id)
    finally:
        engine.dispose()
        get_config.cache_clear()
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


def _migration():
    return importlib.import_module("api.migrations.versions.e7a3c9b1d5f2_backfill_agent_artifact_storage")


def _insert_agent(database, name: str, *, deleted: bool = False) -> UUID:
    agent_id = uuid7()
    with database.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO agent (id, created_at, updated_at, organization_id, name, litellm_key_encrypted, model,"
                " approval_mode, verbose_mode, status, deleted_at)"
                " VALUES (:id, now(), now(), :organization_id, :name, '', '', 'auto', false,"
                " CAST('STOPPED' AS agentstatus), CASE WHEN :deleted THEN now() END)"
            ),
            {"id": agent_id, "organization_id": database.organization_id, "name": name, "deleted": deleted},
        )
    return agent_id


def _insert_bucket(database, agent_id: UUID, state: str) -> None:
    with database.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO artifact_bucket (id, created_at, updated_at, organization_id, agent_id, name,"
                " access_key, secret_key_encrypted, provider_id, state, attempts, retry_at, last_error)"
                " VALUES (:id, '2026-01-01+00', '2026-01-01+00', :organization_id, :agent_id, :name,"
                " :access_key, 'existing-ciphertext', :provider_id, :state, 3, '2026-01-01+00', 'Kept')"
            ),
            {
                "id": uuid7(),
                "organization_id": database.organization_id,
                "agent_id": agent_id,
                "name": bucket_name(agent_id),
                "access_key": "GK" + agent_id.hex,
                "provider_id": f"provider-{agent_id.hex}",
                "state": state,
            },
        )


def _buckets(database, agent_id: UUID) -> list[dict]:
    with database.engine.connect() as connection:
        rows = connection.execute(
            text("SELECT * FROM artifact_bucket WHERE agent_id = :agent_id"), {"agent_id": agent_id}
        )
        return [dict(row) for row in rows.mappings()]


def test_an_agent_without_storage_gets_one_pending_request(database_before_backfill):
    database = database_before_backfill
    agent_id = _insert_agent(database, "Legacy")

    command.upgrade(database.config, BACKFILL_REVISION)

    rows = _buckets(database, agent_id)
    assert_that(rows, has_length(1))
    row = rows[0]
    assert_that(
        row,
        has_entries(
            organization_id=database.organization_id,
            name=bucket_name(agent_id),
            state="PENDING",
            attempts=0,
            provider_id=None,
            last_error=None,
        ),
    )
    assert_that(row["id"], not_none())
    assert_that(row["created_at"], equal_to(row["updated_at"]))
    # Due at once: the next maintenance pass provisions it.
    assert_that(row["retry_at"], equal_to(row["created_at"]))
    assert_that(row["access_key"][:2], equal_to("GK"))
    assert_that(bytes.fromhex(row["access_key"][2:]), has_length(16))
    secret = decrypt_token(row["secret_key_encrypted"], TEST_ENCRYPTION_KEY)
    assert_that(bytes.fromhex(secret), has_length(32))


def test_each_agent_gets_its_own_key(database_before_backfill):
    database = database_before_backfill
    first, second = _insert_agent(database, "First"), _insert_agent(database, "Second")

    command.upgrade(database.config, BACKFILL_REVISION)

    first_row, second_row = _buckets(database, first)[0], _buckets(database, second)[0]
    assert first_row["access_key"] != second_row["access_key"]
    assert decrypt_token(first_row["secret_key_encrypted"], TEST_ENCRYPTION_KEY) != decrypt_token(
        second_row["secret_key_encrypted"], TEST_ENCRYPTION_KEY
    )


@pytest.mark.parametrize("state", ["PENDING", "READY", "DELETING", "DELETED"])
def test_an_agent_that_already_has_a_bucket_row_is_left_alone(database_before_backfill, state):
    database = database_before_backfill
    agent_id = _insert_agent(database, "Has a row")
    _insert_bucket(database, agent_id, state)
    before = _buckets(database, agent_id)

    command.upgrade(database.config, BACKFILL_REVISION)

    assert_that(_buckets(database, agent_id), equal_to(before))


def test_a_deleted_agent_gets_nothing(database_before_backfill):
    database = database_before_backfill
    agent_id = _insert_agent(database, "Deleted", deleted=True)

    command.upgrade(database.config, BACKFILL_REVISION)

    assert_that(_buckets(database, agent_id), empty())


def _run(database, step: str) -> None:
    """Run the revision's upgrade or downgrade again, outside Alembic's version bookkeeping."""
    with database.engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        getattr(_migration(), step)()


def test_running_the_backfill_again_changes_nothing(database_before_backfill):
    database = database_before_backfill
    agent_id = _insert_agent(database, "Legacy")
    command.upgrade(database.config, BACKFILL_REVISION)
    before = _buckets(database, agent_id)
    assert_that(before, has_length(1))

    _run(database, "upgrade")

    assert_that(_buckets(database, agent_id), equal_to(before))


def test_without_an_encryption_key_the_upgrade_succeeds_and_requests_nothing(database_before_backfill, monkeypatch):
    database = database_before_backfill
    monkeypatch.setenv("AGENT_TOKEN_ENCRYPTION_KEY", "")
    get_config.cache_clear()
    agent_id = _insert_agent(database, "Legacy")

    command.upgrade(database.config, BACKFILL_REVISION)

    assert_that(_buckets(database, agent_id), empty())


def test_downgrade_removes_a_request_nothing_has_acted_on(database_before_backfill):
    database = database_before_backfill
    agent_id = _insert_agent(database, "Legacy")
    command.upgrade(database.config, BACKFILL_REVISION)
    assert_that(_buckets(database, agent_id), has_length(1))

    command.downgrade(database.config, PRE_MIGRATION_REVISION)

    assert_that(_buckets(database, agent_id), empty())


@pytest.mark.parametrize(
    "acted_on",
    [
        "state = 'READY', provider_id = 'provider-id'",
        "provider_id = 'provider-id'",
        "attempts = 1, last_error = 'ConnectError', retry_at = retry_at + interval '2 seconds'",
        "state = 'DELETING'",
    ],
)
def test_downgrade_keeps_a_backfilled_request_maintenance_has_acted_on(database_before_backfill, acted_on):
    database = database_before_backfill
    agent_id = _insert_agent(database, "Legacy")
    command.upgrade(database.config, BACKFILL_REVISION)
    with database.engine.begin() as connection:
        connection.execute(text(f"UPDATE artifact_bucket SET {acted_on}"))
    before = _buckets(database, agent_id)

    command.downgrade(database.config, PRE_MIGRATION_REVISION)

    assert_that(_buckets(database, agent_id), equal_to(before))


def test_downgrade_keeps_a_request_made_by_agent_creation_or_provision(database_before_backfill, monkeypatch):
    database = database_before_backfill
    # To the latest revision, not just the backfill: the repository below reads the Agent through
    # the app's model, which has every column later revisions add.
    command.upgrade(database.config, "head")
    agent_id = _insert_agent(database, "Created after the backfill")
    monkeypatch.setenv("DB_CONNECTION_URL", database.engine.url.render_as_string(False))
    get_config.cache_clear()
    config = get_config()
    request = ArtifactBucketRepository(PostgresRepositoryDelegate(config), config).reserve(
        agent_id, database.organization_id
    )
    before = _buckets(database, agent_id)
    assert_that(before, has_length(1))
    assert_that(before[0], has_entries(id=request.id, state="PENDING", provider_id=None, attempts=0))

    command.downgrade(database.config, PRE_MIGRATION_REVISION)

    assert_that(_buckets(database, agent_id), equal_to(before))


def test_artifact_maintenance_provisions_a_backfilled_request(storage):  # noqa: F811
    env, provider = storage
    migration = _migration()
    with given([set_env_variable(env), *_GIVEN]) as context:
        engine = context.postgres_delegate.engine
        with Session(engine) as session:
            # The Agent step writes the row directly, as Agents were before creation requested storage.
            assert_that(
                session.exec(select(ArtifactBucket).where(ArtifactBucket.agent_id == context.agent.id)).all(), empty()
            )

        with when("the backfill runs"), engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()

        with then("the Agent has a pending request"):
            with Session(engine) as session:
                row = session.exec(select(ArtifactBucket).where(ArtifactBucket.agent_id == context.agent.id)).one()
            assert_that(row.state, equal_to("PENDING"))
            assert_that(row.provider_id, none())

        with when("artifact maintenance next runs"):
            worker = ArtifactBucketProvisioner(
                context.injector.get(ArtifactBucketRepository), context.injector.get(AppConfig), provider
            )
            provisioned = worker.run()

        with then("the Agent's storage is ready and holds a file"):
            assert_that(provisioned, equal_to(1))
            with Session(engine) as session:
                row = session.get_one(ArtifactBucket, row.id)
            assert_that(row.state, equal_to("READY"))
            assert_that(row.provider_id, not_none())
            assert_that(publish(context)["state"], is_("READY"))
