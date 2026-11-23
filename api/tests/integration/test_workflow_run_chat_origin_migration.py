"""Migration 8f8ee3274532: a run started from an Agent's chat records where it came from."""

from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from hamcrest import assert_that, equal_to, is_
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import SQLModel

from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.conftest import config
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_agent_workflow_routes import GIVEN, origins, start_from_chat
from api.tests.integration.test_organization_workflow_runs import second_agent
from api.tests.integration.test_workflow_runs import start
from api.tests.integration.test_workflows import create
from api.tests.steps.communication import there_is_a_connection

REVISION = "8f8ee3274532"
PREVIOUS = "b7e2c41d9a63"


def _engine(context):
    return context.injector.get(PostgresRepositoryDelegate).engine


def _guard_exists(context) -> bool:
    with _engine(context).connect() as connection:
        return bool(
            connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname = 'workflow_run_chat_origin_guard'")
            ).scalar_one()
        )


def test_downgrade_removes_origins_and_keeps_runs_and_upgrade_restores_the_table() -> None:
    with given(GIVEN) as context:
        response, _ = start_from_chat(context, create(context))
        run_id = response.json()["id"]
        try:
            with when("the migration is rolled back"):
                command.downgrade(config, PREVIOUS)

            with then("the origin table and its guard are gone and the run remains"):
                assert_that(inspect(_engine(context)).has_table("workflow_run_chat_origin"), is_(False))
                assert_that(_guard_exists(context), is_(False))
                with _engine(context).connect() as connection:
                    count = connection.execute(
                        text("SELECT count(*) FROM workflow_run WHERE id = :id"), {"id": run_id}
                    ).scalar_one()
                assert_that(count, equal_to(1))

            with when("it is applied again"):
                command.upgrade(config, REVISION)

            with then("the table and guard are back, empty"):
                assert_that(inspect(_engine(context)).has_table("workflow_run_chat_origin"), is_(True))
                assert_that(_guard_exists(context), is_(True))
                assert_that(origins(context), equal_to([]))
        finally:
            command.upgrade(config, "head")


def test_the_migrated_table_matches_its_model() -> None:
    with given(GIVEN) as context:
        with _engine(context).connect() as connection:
            differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
        assert_that([diff for diff in differences if "workflow_run_chat_origin" in repr(diff)], equal_to([]))


def _insert(context, run_id, connection_id, membership_id) -> None:
    with _engine(context).begin() as connection:
        connection.execute(
            text(
                "INSERT INTO workflow_run_chat_origin (id, created_at, updated_at, run_id, connection_id, location, "
                "membership_id) VALUES (:id, now(), now(), :run_id, :connection_id, 'chat', :membership_id)"
            ),
            {"id": uuid4(), "run_id": run_id, "connection_id": connection_id, "membership_id": membership_id},
        )


def test_postgres_keeps_an_origin_in_its_runs_scope_and_unchanged() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        run_id = start(context, saved)[0].json()["id"]
        own_connection = context.connection
        other = second_agent(context)
        home = context.agent
        context.agent = other
        there_is_a_connection()(context)
        other_connection, context.agent = context.connection, home

        with then("a connection of another Agent is refused"):
            with pytest.raises(DBAPIError, match="connection scope mismatch"):
                _insert(context, run_id, other_connection.id, context.organization_user.id)

        with then("a Membership of another Organization is refused"):
            from api.tests.steps.organization import there_is_an_organization

            organization = context.organization
            there_is_an_organization(name="Other Organization")(context)
            foreign_membership, context.organization = context.organization_user, organization
            with pytest.raises(DBAPIError, match="membership scope mismatch"):
                _insert(context, run_id, own_connection.id, foreign_membership.id)

        with then("an origin in scope is stored and cannot be changed"):
            _insert(context, run_id, own_connection.id, None)
            with pytest.raises(DBAPIError, match="is immutable"):
                with _engine(context).begin() as connection:
                    connection.execute(
                        text("UPDATE workflow_run_chat_origin SET location = 'elsewhere' WHERE run_id = :id"),
                        {"id": run_id},
                    )

        with then("removing the connection clears only its reference"):
            with _engine(context).begin() as connection:
                connection.execute(
                    text("DELETE FROM communication_connection WHERE id = :id"), {"id": own_connection.id}
                )
            [stored] = origins(context)
            assert_that((stored.connection_id, stored.location), equal_to((None, "chat")))
