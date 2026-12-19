"""An old fingerprint cannot tell us what version an existing pod started with."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from api.tests.helpers.scratch_database import scratch_database


def test_runtime_versions_preserve_legacy_records_across_upgrade_and_downgrade(monkeypatch):
    config = Config(Path(__file__).resolve().parents[2] / "alembic.ini")
    with scratch_database("runtime_versions") as url:
        monkeypatch.setenv("ALEMBIC_DB_URL", url.render_as_string(False))
        command.upgrade(config, "b7e4c19a2d58")
        engine = create_engine(url)
        try:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE agent DROP CONSTRAINT ck_agent_template_pin_state"))
                connection.execute(
                    text(
                        "WITH org AS (INSERT INTO organization (id, created_at, updated_at, name, llm_budget_usd,"
                        " llm_budget_duration) VALUES (gen_random_uuid(), now(), now(), 'Test', 100, '30d') RETURNING id)"
                        " INSERT INTO agent (id, created_at, updated_at, organization_id, name, litellm_key_encrypted,"
                        " model, approval_mode, verbose_mode, status, running_config_digest, pinned_runtime_image)"
                        " SELECT gen_random_uuid(), now(), now(), id, 'Running', '', '', 'auto', false,"
                        " 'RUNNING', 'legacy', 'runtime:previous' FROM org"
                    )
                )
            command.upgrade(config, "e7193a28bf04")
            with engine.connect() as connection:
                row = connection.execute(
                    text(
                        "SELECT running_runtime_image, running_runtime_manifest, running_config_digest, pinned_runtime_image FROM agent"
                    )
                ).one()
                assert tuple(row) == (None, None, "legacy", "runtime:previous")
            command.downgrade(config, "b7e4c19a2d58")
            columns = {column["name"] for column in inspect(engine).get_columns("agent")}
            assert columns.isdisjoint({"running_runtime_image", "running_runtime_manifest"})
            assert "running_config_digest" in columns
        finally:
            engine.dispose()
