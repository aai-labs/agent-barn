"""The migrations that publish new platform template versions for coworker behaviour, plain
schedules (49fac0fd2987), platform rules (d3f8b1a6c274) and progress rules (b7d2e4f9a136), work from realistic rows and
leave edited or absent lineages alone."""

import importlib.util
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid7

import pytest
from alembic import command
from alembic.config import Config
from hamcrest import assert_that, contains_string, empty, equal_to, is_not
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from api.domains.templates.predefined import PREDEFINED_TEMPLATES
from api.domains.templates.predefined.loader import SEEDS_DIR

PRE_MIGRATION_REVISION = "e7a3c9b1d5f2"
CURRENT_REVISION = "49fac0fd2987"
PLATFORM_RULES_REVISION = "d3f8b1a6c274"
PRE_PROGRESS_RULES_REVISION = "f4a61c8e27d3"
PROGRESS_RULES_REVISION = "b7d2e4f9a136"
PLATFORM_RULES_FIELDS = ("soul_md", "agents_md", "boot_md", "heartbeat_md")
SEEDS = {template.key: template for template in PREDEFINED_TEMPLATES}
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
DOC_AGENTS_V1 = """### Step 4: Create cron jobs

1. **doc-scan** — daily (`0 6 * * *`); task: "Run documentation scan — cron:doc-scan in AGENTS.md"
2. **weekly-digest** — weekly on the team's chosen day/time, default Monday 09:00 (`0 9 * * MON`); task: "Post weekly shipped digest — cron:weekly-digest in AGENTS.md"
"""
DOC_BOOT_V1 = """## 2. Cron Maintenance

- **doc-scan** — daily (`0 6 * * *`)
- **weekly-digest** — weekly, default Monday 09:00 (`0 9 * * MON`)
"""
EMAIL_AGENTS_V1 = """### Step 3: Create the cron job

- `hourly` → `0 * * * *`
- `4h` → `0 */4 * * *`
- `daily` → `0 9 * * *`
"""
EMAIL_AGENTS_V2 = """### Step 3: Create the cron job

- `hourly` → every hour
- `4h` → every 4 hours
- `daily` → every day at 09:00
"""


@contextmanager
def _database_at(revision: str, monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"template_versions_{uuid7().hex}"
    admin_engine = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database_name}"'))

    target_url = source_url.set(database=database_name)
    monkeypatch.setenv("ALEMBIC_DB_URL", target_url.render_as_string(False))
    config = Config(ALEMBIC_INI)
    command.upgrade(config, revision)
    engine = create_engine(target_url)
    try:
        yield SimpleNamespace(config=config, engine=engine)
    finally:
        engine.dispose()
        with admin_engine.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :database_name AND pid <> pg_backend_pid()"
                ),
                {"database_name": database_name},
            )
            connection.execute(text(f'DROP DATABASE "{database_name}"'))
        admin_engine.dispose()


@pytest.fixture
def database_before_plain_schedules(monkeypatch):
    with _database_at(PRE_MIGRATION_REVISION, monkeypatch) as database:
        yield database


@pytest.fixture
def database_before_platform_rules(monkeypatch):
    with _database_at(CURRENT_REVISION, monkeypatch) as database:
        yield database


@pytest.fixture
def database_before_progress_rules(monkeypatch):
    with _database_at(PRE_PROGRESS_RULES_REVISION, monkeypatch) as database:
        yield database


def _template(connection, key: str, *, agents_md: str, boot_md: str = "boot", version: int = 1) -> UUID:
    template_id = uuid7()
    connection.execute(
        text(
            "INSERT INTO platform_template (id, created_at, updated_at, template_key, template_name, version, "
            "description, soul_md, identity_md, user_md, tools_md, agents_md, boot_md, bootstrap_md, heartbeat_md) "
            "VALUES (:id, :now, :now, :key, :key, :version, 'description', 'soul', 'identity', 'user', 'tools', "
            ":agents_md, :boot_md, 'bootstrap', 'heartbeat')"
        ),
        {
            "id": template_id,
            "now": datetime.now(UTC),
            "key": key,
            "version": version,
            "agents_md": agents_md,
            "boot_md": boot_md,
        },
    )
    return template_id


def _required_skill(connection, template_id: UUID, group_key: str | None) -> UUID:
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
            "skill_version, group_key) VALUES (:id, :now, :now, :template_id, :skill_id, 3, :group_key)"
        ),
        {"id": uuid7(), "now": now, "template_id": template_id, "skill_id": skill_id, "group_key": group_key},
    )
    return skill_id


def _versions(connection, key: str) -> list:
    return list(
        connection.execute(
            text(
                "SELECT id, version, agents_md, boot_md, soul_md, description FROM platform_template "
                "WHERE template_key = :key ORDER BY version"
            ),
            {"key": key},
        )
    )


def _skills(connection, template_id: UUID) -> set[tuple]:
    rows = connection.execute(
        text("SELECT skill_id, skill_version, group_key FROM platform_template_skill WHERE template_id = :id"),
        {"id": template_id},
    )
    return {tuple(row) for row in rows}


def test_migration_publishes_the_next_version_with_plain_schedules_and_the_same_skills(
    database_before_plain_schedules,
):
    database = database_before_plain_schedules
    with database.engine.begin() as connection:
        doc_v1 = _template(connection, "documentation-agent", agents_md=DOC_AGENTS_V1, boot_md=DOC_BOOT_V1)
        email_v1 = _template(connection, "email-reminder", agents_md=EMAIL_AGENTS_V1)
        _required_skill(connection, doc_v1, None)
        _required_skill(connection, doc_v1, "source")
        _required_skill(connection, email_v1, None)

    command.upgrade(database.config, CURRENT_REVISION)

    with database.engine.connect() as connection:
        doc = _versions(connection, "documentation-agent")
        email = _versions(connection, "email-reminder")
        assert_that([row.version for row in doc], equal_to([1, 2]))
        assert_that([row.version for row in email], equal_to([1, 2]))
        assert_that(doc[0].agents_md, equal_to(DOC_AGENTS_V1))
        assert_that(doc[1].agents_md, contains_string("1. **doc-scan** — daily at 06:00; task:"))
        assert_that(doc[1].agents_md, contains_string("by default every Monday at 09:00; task:"))
        assert_that(doc[1].boot_md, contains_string("- **doc-scan** — daily at 06:00\n"))
        assert_that(email[1].agents_md, contains_string("- `4h` → every 4 hours\n"))
        for row in (doc[1], email[1]):
            assert_that(row.agents_md + row.boot_md, is_not(contains_string("* *")))
        assert_that((doc[1].soul_md, doc[1].description), equal_to(("soul", "description")))
        assert_that(_skills(connection, doc[1].id), equal_to(_skills(connection, doc_v1)))
        assert_that(_skills(connection, email[1].id), equal_to(_skills(connection, email_v1)))


def test_migration_leaves_a_lineage_alone_when_an_old_line_was_edited(database_before_plain_schedules):
    database = database_before_plain_schedules
    edited = DOC_AGENTS_V1.replace("default Monday 09:00 (`0 9 * * MON`)", "Friday 16:00 (`0 16 * * FRI`)")
    with database.engine.begin() as connection:
        _template(connection, "documentation-agent", agents_md=edited, boot_md=DOC_BOOT_V1)

    command.upgrade(database.config, CURRENT_REVISION)

    with database.engine.connect() as connection:
        assert_that([row.version for row in _versions(connection, "documentation-agent")], equal_to([1]))


def test_migration_does_nothing_on_an_empty_database(database_before_plain_schedules):
    database = database_before_plain_schedules

    command.upgrade(database.config, CURRENT_REVISION)

    with database.engine.connect() as connection:
        assert_that(list(connection.execute(text("SELECT id FROM platform_template"))), empty())


def test_downgrade_keeps_every_published_version(database_before_plain_schedules):
    database = database_before_plain_schedules
    with database.engine.begin() as connection:
        doc_v1 = _template(connection, "documentation-agent", agents_md=DOC_AGENTS_V1, boot_md=DOC_BOOT_V1)
        _required_skill(connection, doc_v1, None)
        _template(connection, "email-reminder", agents_md=EMAIL_AGENTS_V1)
        _template(connection, "email-reminder", agents_md=EMAIL_AGENTS_V2, version=2)

    command.upgrade(database.config, CURRENT_REVISION)
    with database.engine.connect() as connection:
        published_doc_v2 = _versions(connection, "documentation-agent")[1]
    command.downgrade(database.config, PRE_MIGRATION_REVISION)

    with database.engine.connect() as connection:
        assert_that([row.version for row in _versions(connection, "documentation-agent")], equal_to([1, 2]))
        assert_that(_versions(connection, "documentation-agent")[1].id, equal_to(published_doc_v2.id))
        assert_that(len(_skills(connection, published_doc_v2.id)), equal_to(1))
        assert_that([row.version for row in _versions(connection, "email-reminder")], equal_to([1, 2]))


def test_seed_files_already_carry_the_plain_schedules():
    doc_agents = (SEEDS_DIR / "documentation-agent" / "agents.md").read_text(encoding="utf-8")
    doc_boot = (SEEDS_DIR / "documentation-agent" / "boot.md").read_text(encoding="utf-8")
    email_agents = (SEEDS_DIR / "email-reminder" / "agents.md").read_text(encoding="utf-8")
    assert_that(doc_agents, contains_string("1. **doc-scan** — daily at 06:00; task:"))
    assert_that(doc_boot, contains_string("- **doc-scan** — daily at 06:00\n"))
    assert_that(email_agents, contains_string("- `hourly` → every hour\n"))


def _replacements(revision: str) -> dict[str, dict[str, list[tuple[str, str]]]]:
    (path,) = (ALEMBIC_INI.parent / "migrations" / "versions").glob(f"{revision}_*.py")
    spec = importlib.util.spec_from_file_location(f"migration_{revision}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.REPLACEMENTS


def _seed_before_platform_rules(key: str) -> dict[str, str]:
    content = {}
    for field in PLATFORM_RULES_FIELDS:
        seed = getattr(SEEDS[key], field)
        for old, new in _replacements(PLATFORM_RULES_REVISION)[key].get(field, []):
            assert_that(seed.count(new), equal_to(1), f"{key} {field}: {new}")
            seed = seed.replace(new, old)
        content[field] = seed
    return content


def _platform_template(connection, key: str, content: dict[str, str]) -> UUID:
    template_id = _template(connection, key, agents_md=content["agents_md"], boot_md=content["boot_md"])
    connection.execute(
        text("UPDATE platform_template SET soul_md = :soul_md, heartbeat_md = :heartbeat_md WHERE id = :id"),
        {"id": template_id, "soul_md": content["soul_md"], "heartbeat_md": content["heartbeat_md"]},
    )
    return template_id


def _latest(connection, key: str):
    return connection.execute(
        text(
            "SELECT id, version, soul_md, agents_md, boot_md, heartbeat_md FROM platform_template "
            "WHERE template_key = :key ORDER BY version DESC LIMIT 1"
        ),
        {"key": key},
    ).one()


def test_platform_rules_migration_publishes_the_seed_text_with_the_same_skills(database_before_platform_rules):
    database = database_before_platform_rules
    keys = sorted(_replacements(PLATFORM_RULES_REVISION))
    assert_that(
        keys, equal_to(["code-reviewer", "documentation-agent", "email-reminder", "jira-task-helper", "scrum-master"])
    )
    with database.engine.begin() as connection:
        first = {key: _platform_template(connection, key, _seed_before_platform_rules(key)) for key in keys}
        for template_id in first.values():
            _required_skill(connection, template_id, None)

    command.upgrade(database.config, PLATFORM_RULES_REVISION)

    with database.engine.connect() as connection:
        for key in keys:
            latest = _latest(connection, key)
            assert_that(latest.version, equal_to(2), key)
            for field in PLATFORM_RULES_FIELDS:
                assert_that(latest._mapping[field], equal_to(getattr(SEEDS[key], field)), f"{key} {field}")
            assert_that(_skills(connection, latest.id), equal_to(_skills(connection, first[key])))


def test_platform_rules_migration_leaves_an_edited_template_alone(database_before_platform_rules):
    database = database_before_platform_rules
    content = _seed_before_platform_rules("email-reminder")
    content["heartbeat_md"] = "# HEARTBEAT.md\n\nOur own text.\n"
    with database.engine.begin() as connection:
        _platform_template(connection, "email-reminder", content)

    command.upgrade(database.config, PLATFORM_RULES_REVISION)

    with database.engine.connect() as connection:
        assert_that(_latest(connection, "email-reminder").version, equal_to(1))


def test_platform_rules_downgrade_keeps_the_published_version(database_before_platform_rules):
    database = database_before_platform_rules
    with database.engine.begin() as connection:
        _platform_template(connection, "scrum-master", _seed_before_platform_rules("scrum-master"))

    command.upgrade(database.config, PLATFORM_RULES_REVISION)
    command.downgrade(database.config, CURRENT_REVISION)

    with database.engine.connect() as connection:
        assert_that(_latest(connection, "scrum-master").version, equal_to(2))


def _general_purpose_before_progress_rules() -> str:
    ((old, new),) = _replacements(PROGRESS_RULES_REVISION)["general-purpose"]["agents_md"]
    seed = SEEDS["general-purpose"].agents_md
    assert_that(seed.count(new), equal_to(1))
    return seed.replace(new, old)


def test_progress_rules_migration_publishes_the_seed_text_and_downgrade_keeps_it(database_before_progress_rules):
    database = database_before_progress_rules
    before = _general_purpose_before_progress_rules()
    assert_that(before, contains_string("within about three minutes"))
    with database.engine.begin() as connection:
        first = _template(connection, "general-purpose", agents_md=before)
        _required_skill(connection, first, None)

    command.upgrade(database.config, PROGRESS_RULES_REVISION)
    command.downgrade(database.config, PRE_PROGRESS_RULES_REVISION)

    with database.engine.connect() as connection:
        latest = _latest(connection, "general-purpose")
        assert_that(latest.version, equal_to(2))
        assert_that(latest.agents_md, equal_to(SEEDS["general-purpose"].agents_md))
        assert_that(latest.boot_md, equal_to("boot"))
        assert_that(_skills(connection, latest.id), equal_to(_skills(connection, first)))


def test_progress_rules_migration_leaves_an_edited_template_alone(database_before_progress_rules):
    database = database_before_progress_rules
    with database.engine.begin() as connection:
        _template(connection, "general-purpose", agents_md="# AGENTS.md\n\nOur own text.\n")

    command.upgrade(database.config, PROGRESS_RULES_REVISION)

    with database.engine.connect() as connection:
        assert_that(_latest(connection, "general-purpose").version, equal_to(1))
