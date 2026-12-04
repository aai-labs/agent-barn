"""The migration that lets restore point archives live in Garage, on a database of its own."""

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

BEFORE = "b7d2e4f9a136"
GARAGE_STORAGE = "14f9f177f487"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture
def database_before_garage_storage(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"restore_point_garage_{uuid7().hex}"
    admin_engine = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    target_url = source_url.set(database=database_name)
    monkeypatch.setenv("ALEMBIC_DB_URL", target_url.render_as_string(False))
    config = Config(ALEMBIC_INI)
    command.upgrade(config, BEFORE)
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


def _insert_restore_point(connection, status: str) -> None:
    organization_id = uuid7()
    agent_id = uuid7()
    restore_point_id = uuid7()
    connection.execute(
        text(
            "INSERT INTO organization (id, created_at, updated_at, name, llm_budget_usd, llm_budget_duration)"
            " VALUES (:id, now(), now(), 'Restore points', 100, '30d')"
        ),
        {"id": organization_id},
    )
    connection.execute(
        text(
            "INSERT INTO agent (id, created_at, updated_at, organization_id, name, litellm_key_encrypted, model,"
            " approval_mode, verbose_mode, status, deleted_at)"
            # Soft-deleted, so it needs no template pin; its restore point rows are what matter.
            " VALUES (:id, now(), now(), :organization_id, 'Agent', '', '', 'auto', false, 'STOPPED', now())"
        ),
        {"id": agent_id, "organization_id": organization_id},
    )
    connection.execute(
        text(
            "INSERT INTO agent_restore_point (id, created_at, updated_at, agent_id, status, origin, agent_type,"
            " pvc_name, config_manifest)"
            " VALUES (:id, now(), now(), :agent_id, CAST(:status AS restorepointstatus), 'MANUAL', 'openclaw',"
            " :pvc_name, '{}')"
        ),
        {
            "id": restore_point_id,
            "agent_id": agent_id,
            "status": status,
            "pvc_name": f"restore-point-{restore_point_id}",
        },
    )


def _rows(engine):
    with engine.connect() as connection:
        return [
            tuple(row)
            for row in connection.execute(
                text(
                    "SELECT status::text, storage_backend::text, archive_format::text, transfer_attempts,"
                    " pvc_name IS NOT NULL FROM agent_restore_point ORDER BY status"
                )
            )
        ]


def test_every_existing_restore_point_is_a_gzip_archive_on_a_pvc(database_before_garage_storage):
    database = database_before_garage_storage
    with database.engine.begin() as connection:
        _insert_restore_point(connection, "READY")
        _insert_restore_point(connection, "FAILED")

    command.upgrade(database.config, GARAGE_STORAGE)

    assert_that(
        _rows(database.engine),
        equal_to([("FAILED", "PVC", "TAR_GZ", 0, True), ("READY", "PVC", "TAR_GZ", 0, True)]),
    )


def test_downgrade_refuses_while_any_archive_is_in_garage(database_before_garage_storage):
    database = database_before_garage_storage
    with database.engine.begin() as connection:
        _insert_restore_point(connection, "READY")
    command.upgrade(database.config, GARAGE_STORAGE)
    with database.engine.begin() as connection:
        connection.execute(text("UPDATE agent_restore_point SET storage_backend = 'GARAGE', pvc_name = NULL"))

    with pytest.raises(RuntimeError, match="stored in Garage"):
        command.downgrade(database.config, BEFORE)


def _insert_bucket(connection, state: str) -> None:
    connection.execute(
        text(
            "INSERT INTO restore_point_bucket (id, created_at, updated_at, organization_id, agent_id, name,"
            " access_key, secret_key_encrypted, state, attempts, retry_at)"
            " VALUES (:id, now(), now(), :organization_id, :agent_id, :name, :name, '', :state, 0, now())"
        ),
        {
            "id": uuid7(),
            "organization_id": uuid7(),
            "agent_id": uuid7(),
            "name": f"bucket-{uuid7().hex}",
            "state": state,
        },
    )


@pytest.mark.parametrize("state", ["PENDING", "READY", "DELETING"])
def test_downgrade_refuses_while_a_bucket_is_not_reclaimed(database_before_garage_storage, state):
    database = database_before_garage_storage
    command.upgrade(database.config, GARAGE_STORAGE)
    with database.engine.begin() as connection:
        _insert_bucket(connection, state)

    with pytest.raises(RuntimeError, match="Reclaim the restore-point buckets"):
        command.downgrade(database.config, BEFORE)


def test_downgrade_restores_the_pvc_only_schema(database_before_garage_storage):
    database = database_before_garage_storage
    with database.engine.begin() as connection:
        _insert_restore_point(connection, "READY")
    command.upgrade(database.config, GARAGE_STORAGE)
    with database.engine.begin() as connection:
        _insert_bucket(connection, "DELETED")

    command.downgrade(database.config, BEFORE)

    with database.engine.connect() as connection:
        nullable = connection.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns"
                " WHERE table_name = 'agent_restore_point' AND column_name = 'pvc_name'"
            )
        ).scalar_one()
        bucket_table = connection.execute(text("SELECT to_regclass('restore_point_bucket')")).scalar_one()
    assert_that((nullable, bucket_table), equal_to(("NO", None)))


TRANSFER_TIMES = "45251a33fdb6"


@pytest.mark.parametrize(
    "holding",
    [
        "transfer_job_name = 'rp-mv-running'",
        "storage_backend = 'GARAGE', object_key = 'x/archive.tar.gz', transferred_at = now()",
    ],
)
def test_transfer_times_downgrade_refuses_while_a_restore_point_moves_or_keeps_its_old_volume(
    database_before_garage_storage, holding
):
    database = database_before_garage_storage
    with database.engine.begin() as connection:
        _insert_restore_point(connection, "READY")
    command.upgrade(database.config, TRANSFER_TIMES)
    with database.engine.begin() as connection:
        connection.execute(text(f"UPDATE agent_restore_point SET {holding}"))

    with pytest.raises(RuntimeError, match="old volumes"):
        command.downgrade(database.config, GARAGE_STORAGE)


def test_transfer_times_downgrade_drops_its_columns(database_before_garage_storage):
    database = database_before_garage_storage
    with database.engine.begin() as connection:
        _insert_restore_point(connection, "READY")
    command.upgrade(database.config, TRANSFER_TIMES)

    command.downgrade(database.config, GARAGE_STORAGE)

    with database.engine.connect() as connection:
        columns = connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'agent_restore_point'"
                " AND column_name IN ('transfer_attempted_at', 'transferred_at')"
            )
        ).all()
    assert_that(columns, equal_to([]))
    assert_that(_rows(database.engine), equal_to([("READY", "PVC", "TAR_GZ", 0, True)]))
