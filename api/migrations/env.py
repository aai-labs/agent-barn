import os
from logging.config import fileConfig

import alembic_postgresql_enum  # noqa: F401
from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

import api.domains.agent_memory.models
import api.domains.agent_memory.platform_models
import api.domains.agent_schedules.models
import api.domains.agent_settings.models
import api.domains.agent_sizes.models
import api.domains.agent_storage_sizes.models
import api.domains.agent_tasks.models
import api.domains.agent_webhooks.models
import api.domains.agents.leftover_models
import api.domains.agents.models
import api.domains.analytics.models
import api.domains.anomalies.models
import api.domains.api_keys.models
import api.domains.artifacts.models
import api.domains.auth.models
import api.domains.billing.models
import api.domains.business_value.models
import api.domains.communications.models
import api.domains.connected_apps.models
import api.domains.conversations.models
import api.domains.costs.models
import api.domains.custom_api.models
import api.domains.decisions.models
import api.domains.egress.models
import api.domains.environment_health.alert_models
import api.domains.events.models
import api.domains.events.security_audit
import api.domains.file_sync.models
import api.domains.integrations.models
import api.domains.llm_providers.models
import api.domains.mcp_servers.models
import api.domains.onboarding.models
import api.domains.organizations.models
import api.domains.playbooks.models
import api.domains.playbooks.platform_models
import api.domains.rbac.models
import api.domains.restore_points.models
import api.domains.shared_credentials.models
import api.domains.shared_transcripts.models
import api.domains.skills.models
import api.domains.slack_links.models
import api.domains.subscriptions.models
import api.domains.sync_provider.models
import api.domains.template_checks.models
import api.domains.templates.models
import api.domains.tiers.models
import api.domains.tool_calls.models
import api.domains.users.models
import api.domains.users.organization_users.models
import api.domains.workflows.models
import api.domains.workflows.proposal_models
import api.domains.workflows.run_models  # noqa: F401
from api.core.config import get_config
from api.migrations.autogenerate import include_object

config = context.config
connection_url = str(get_config().db_connection_url)

db_url_override = os.environ.get("ALEMBIC_DB_URL")
if db_url_override and db_url_override != "":
    connection_url = db_url_override

config.set_main_option("sqlalchemy.url", connection_url)

if config.config_file_name is not None:
    # The model imports above create every api.* logger before this runs, and
    # fileConfig disables existing loggers unless told otherwise. In-process
    # callers -- the test harness runs migrations against a live app -- would
    # otherwise silence application logging for the rest of the process.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = SQLModel.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
