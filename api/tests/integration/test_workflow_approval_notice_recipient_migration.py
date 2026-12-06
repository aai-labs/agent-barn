"""Migration e4b7c2a91d53: approval requests for Approval steps, and to the run's initiator."""

from uuid import UUID

import pytest
from alembic import command
from hamcrest import assert_that, equal_to, is_
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.conftest import config
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_workflows import _GIVEN, create

REVISION = "e4b7c2a91d53"
PREVIOUS = "7d1e5a9c3b20"


def _engine(context):
    return context.injector.get(PostgresRepositoryDelegate).engine


def _columns(context, table: str) -> set[str]:
    return {column["name"] for column in inspect(_engine(context)).get_columns(table)}


def _stored(context, workflow_id: UUID) -> tuple:
    with _engine(context).connect() as connection:
        return tuple(
            connection.execute(
                text("SELECT approval_notice_enabled, approval_notice_recipient FROM workflow WHERE id = :id"),
                {"id": workflow_id},
            ).one()
        )


def _update(context, workflow_id: UUID, assignments: str, **values) -> None:
    with _engine(context).begin() as connection:
        connection.execute(text(f"UPDATE workflow SET {assignments} WHERE id = :id"), {"id": workflow_id, **values})


def test_upgrade_keeps_existing_workflows_sending_to_their_chosen_user() -> None:
    with given(_GIVEN) as context:
        workflow_id = UUID(create(context)["id"])
        command.downgrade(config, PREVIOUS)
        try:
            with then("the previous schema has no recipient and no Approval step notices"):
                assert_that("approval_notice_recipient" in _columns(context, "workflow"), is_(False))
                assert_that("step_approval_id" in _columns(context, "workflow_approval_notice"), is_(False))
            _update(
                context,
                workflow_id,
                "approval_notice_enabled = true, approval_notice_platform = 'slack', "
                "approval_notice_user_id = 'U0DECIDER', approval_notice_team_id = 'T0APPROVE'",
            )

            with when("the migration is applied"):
                command.upgrade(config, REVISION)

            with then("the workflow still sends to the user it chose"):
                assert_that(_stored(context, workflow_id), equal_to((True, "slack_user")))
                assert_that(
                    {"step_approval_id", "recipient", "membership_id"} <= _columns(context, "workflow_approval_notice"),
                    is_(True),
                )
        finally:
            command.upgrade(config, "head")


def test_the_database_accepts_the_initiator_without_a_user_and_refuses_an_unknown_recipient() -> None:
    with given(_GIVEN) as context:
        workflow_id = UUID(create(context)["id"])
        _update(
            context,
            workflow_id,
            "approval_notice_enabled = true, approval_notice_platform = 'slack', "
            "approval_notice_recipient = 'run_initiator'",
        )
        assert_that(_stored(context, workflow_id), equal_to((True, "run_initiator")))
        with pytest.raises(IntegrityError):
            _update(context, workflow_id, "approval_notice_recipient = 'everyone'")


def test_downgrade_turns_off_workflows_sending_to_the_initiator() -> None:
    with given(_GIVEN) as context:
        workflow_id = UUID(create(context)["id"])
        _update(
            context,
            workflow_id,
            "approval_notice_enabled = true, approval_notice_platform = 'slack', "
            "approval_notice_recipient = 'run_initiator'",
        )
        try:
            with when("the migration is rolled back"):
                command.downgrade(config, PREVIOUS)

            with then("the workflow no longer sends approval requests"):
                assert_that("approval_notice_recipient" in _columns(context, "workflow"), is_(False))
                with _engine(context).connect() as connection:
                    assert_that(
                        connection.execute(
                            text("SELECT approval_notice_enabled FROM workflow WHERE id = :id"), {"id": workflow_id}
                        ).scalar_one(),
                        is_(False),
                    )
        finally:
            command.upgrade(config, "head")
