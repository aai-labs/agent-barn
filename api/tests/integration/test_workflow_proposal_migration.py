"""Migration 0278405162d2: Workflow Proposals wait for the Member's confirmation."""

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from hamcrest import assert_that, equal_to, is_
from sqlalchemy import inspect, text
from sqlmodel import SQLModel

from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.conftest import config
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_agent_workflow_routes import GIVEN, proposals, start_from_chat
from api.tests.integration.test_workflows import create

REVISION = "0278405162d2"
PREVIOUS = "cedffd50dc9e"


def _engine(context):
    return context.injector.get(PostgresRepositoryDelegate).engine


def _guard_exists(context) -> bool:
    with _engine(context).connect() as connection:
        return bool(
            connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname = 'workflow_proposal_guard'")
            ).scalar_one()
        )


def test_downgrade_drops_proposals_and_upgrade_restores_the_table() -> None:
    with given(GIVEN) as context:
        response, _ = start_from_chat(context, create(context))
        assert_that(response.status_code, equal_to(202), response.text)
        try:
            with when("the migration is rolled back"):
                command.downgrade(config, PREVIOUS)

            with then("the table and its guard are gone and the workflow remains"):
                assert_that(inspect(_engine(context)).has_table("workflow_proposal"), is_(False))
                assert_that(_guard_exists(context), is_(False))
                with _engine(context).connect() as connection:
                    assert_that(connection.execute(text("SELECT count(*) FROM workflow")).scalar_one(), equal_to(1))

            with when("it is applied again"):
                command.upgrade(config, REVISION)

            with then("the table and guard are back, empty"):
                assert_that(_guard_exists(context), is_(True))
                assert_that(proposals(context), equal_to([]))
        finally:
            command.upgrade(config, "head")


def test_the_migrated_table_matches_its_model() -> None:
    with given(GIVEN) as context:
        with _engine(context).connect() as connection:
            differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
        assert_that([diff for diff in differences if "workflow_proposal" in repr(diff)], equal_to([]))
