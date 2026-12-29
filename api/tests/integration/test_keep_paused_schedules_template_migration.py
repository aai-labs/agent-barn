"""The migration that publishes platform template versions whose startup check leaves paused and
removed jobs alone (6e64d8c7b7d7) produces the seed text and leaves edited lineages alone."""

import importlib.util
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid7

import pytest
from alembic import command
from alembic.config import Config
from hamcrest import assert_that, equal_to
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from api.domains.templates.predefined import PREDEFINED_TEMPLATES

PRE_MIGRATION_REVISION = "45d01cdfea6f"
REVISION = "6e64d8c7b7d7"
SEEDS = {template.key: template for template in PREDEFINED_TEMPLATES}
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def _migration():
    (path,) = (ALEMBIC_INI.parent / "migrations" / "versions").glob(f"{REVISION}_*.py")
    spec = importlib.util.spec_from_file_location("keep_paused_schedules_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def database(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    name = f"keep_paused_{uuid7().hex}"
    admin = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    target_url = source_url.set(database=name)
    monkeypatch.setenv("ALEMBIC_DB_URL", target_url.render_as_string(False))
    config = Config(ALEMBIC_INI)
    command.upgrade(config, PRE_MIGRATION_REVISION)
    engine = create_engine(target_url)
    try:
        yield SimpleNamespace(config=config, engine=engine)
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name AND pid <> pg_backend_pid()"
                ),
                {"name": name},
            )
            connection.execute(text(f'DROP DATABASE "{name}"'))
        admin.dispose()


def _seed_before(key: str) -> str:
    boot = SEEDS[key].boot_md
    for old, new in _migration().REPLACEMENTS[key]["boot_md"]:
        assert_that(boot.count(new), equal_to(1), key)
        boot = boot.replace(new, old)
    return boot


def _template(connection, key: str, boot_md: str) -> UUID:
    template_id = uuid7()
    connection.execute(
        text(
            "INSERT INTO platform_template (id, created_at, updated_at, template_key, template_name, version, "
            "description, soul_md, identity_md, user_md, tools_md, agents_md, boot_md, bootstrap_md, heartbeat_md) "
            "VALUES (:id, :now, :now, :key, :key, 1, 'description', 'soul', 'identity', 'user', 'tools', "
            "'agents', :boot_md, 'bootstrap', 'heartbeat')"
        ),
        {"id": template_id, "now": datetime.now(UTC), "key": key, "boot_md": boot_md},
    )
    return template_id


def _required_skill(connection, template_id: UUID) -> None:
    skill_id = uuid7()
    now = datetime.now(UTC)
    slug = f"skill-{skill_id.hex[-12:]}"
    connection.execute(
        text(
            "INSERT INTO skill (id, created_at, updated_at, name, source, required_providers, slug, root_dir, "
            "entry_path) VALUES (:id, :now, :now, :slug, 'aai_cli', '[]', :slug, :slug, 'SKILL.md')"
        ),
        {"id": skill_id, "now": now, "slug": slug},
    )
    connection.execute(
        text(
            "INSERT INTO skill_version (id, created_at, updated_at, skill_id, version, required_providers) "
            "VALUES (:id, :now, :now, :skill_id, 3, '[]')"
        ),
        {"id": uuid7(), "now": now, "skill_id": skill_id},
    )
    connection.execute(
        text(
            "INSERT INTO platform_template_skill (id, created_at, updated_at, template_id, skill_id, "
            "skill_version, group_key) VALUES (:id, :now, :now, :template_id, :skill_id, 3, NULL)"
        ),
        {"id": uuid7(), "now": now, "template_id": template_id, "skill_id": skill_id},
    )


def _latest(connection, key: str):
    return connection.execute(
        text(
            "SELECT id, version, boot_md FROM platform_template WHERE template_key = :key ORDER BY version DESC LIMIT 1"
        ),
        {"key": key},
    ).one()


def _skills(connection, template_id: UUID) -> set[tuple]:
    rows = connection.execute(
        text("SELECT skill_id, skill_version FROM platform_template_skill WHERE template_id = :id"),
        {"id": template_id},
    )
    return {tuple(row) for row in rows}


def test_publishes_the_seed_startup_check_with_the_same_skills(database):
    keys = sorted(_migration().REPLACEMENTS)
    assert_that(keys, equal_to(["code-reviewer", "documentation-agent", "email-reminder", "scrum-master"]))
    with database.engine.begin() as connection:
        first = {key: _template(connection, key, _seed_before(key)) for key in keys}
        for template_id in first.values():
            _required_skill(connection, template_id)

    command.upgrade(database.config, REVISION)

    with database.engine.connect() as connection:
        for key in keys:
            latest = _latest(connection, key)
            assert_that(latest.version, equal_to(2), key)
            assert_that(latest.boot_md, equal_to(SEEDS[key].boot_md), key)
            assert_that(_skills(connection, latest.id), equal_to(_skills(connection, first[key])))


@pytest.mark.parametrize(
    "boot_md",
    [
        lambda: "# BOOT.md\n\nOur own startup check.\n",
        lambda: SEEDS["scrum-master"].boot_md,
    ],
    ids=["edited", "already-published"],
)
def test_leaves_an_edited_or_already_published_template_alone(database, boot_md):
    with database.engine.begin() as connection:
        _template(connection, "scrum-master", boot_md())

    command.upgrade(database.config, REVISION)

    with database.engine.connect() as connection:
        assert_that(_latest(connection, "scrum-master").version, equal_to(1))
