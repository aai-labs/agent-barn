from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi import status
from hamcrest import assert_that, contains_inanyorder, empty, equal_to, has_entries, not_none
from sqlmodel import Session, col, select

from api.domains.agents.event_handlers import AgentFailureEmailHandler
from api.domains.agents.model_cutoff import SWEEP_ACTOR, AgentModelCutoffService
from api.domains.agents.models import Agent, AgentStatus, StorageMoveStep
from api.domains.agents.provisioning_errors import runtime_crashed_failure
from api.domains.agents.service import AgentService
from api.domains.events.catalog import AGENT_FAILED, AGENT_STOPPED
from api.domains.events.models import OutboxMessage
from api.domains.rbac.catalog import AGENT_OWNER_ROLE_ID, AGENT_VIEWER_ROLE_ID
from api.domains.users.organization_users.models import OrganizationRole, OrganizationUser
from api.tests.core.givenpy import given
from api.tests.integration.test_agent_bots import _GIVEN, _k8s, _parent_with_bots, _start, _stored
from api.tests.integration.test_agent_model_cutoff import (
    _close_openrouter_to_acme,
    _organization,
    _running,
)
from api.tests.steps.agent import there_is_agent_access, there_is_an_agent
from api.tests.steps.user import there_is_a_user


def _session(context) -> Session:
    return Session(context.postgres_delegate.engine)


def _events(context, event_name: str = AGENT_FAILED) -> list[OutboxMessage]:
    with _session(context) as session:
        return list(
            session.exec(
                select(OutboxMessage)
                .where(col(OutboxMessage.event_name) == event_name)
                .order_by(col(OutboxMessage.occurred_at))
            ).all()
        )


def _failures(context) -> list[tuple[str, bool]]:
    return [(event.payload["agent_id"], event.payload["send_email"]) for event in _events(context)]


def _change(context, agent_id: UUID, **values) -> None:
    with _session(context) as session:
        agent = session.get_one(Agent, agent_id)
        for name, value in values.items():
            setattr(agent, name, value)
        session.add(agent)
        session.commit()


def _cluster_refuses(context) -> None:
    _k8s(context).create_deployment.side_effect = RuntimeError("cluster said no to secret-name")


def test_a_failed_start_raises_one_event_that_asks_for_an_email():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        _cluster_refuses(context)

        _start(context)

        (event,) = _events(context)
        assert_that(event.organization_id, equal_to(context.organization.id))
        assert_that(
            event.payload,
            equal_to(
                {
                    "organization_id": str(context.organization.id),
                    "agent_id": str(context.parent.id),
                    "agent_name": "Parent",
                    "runtime": "hermes",
                    "failure_code": "PROVISIONING_FAILED",
                    "send_email": True,
                }
            ),
        )


def test_a_second_failure_within_the_hour_is_not_emailed_and_one_after_it_is():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        _cluster_refuses(context)
        agent_id = str(context.parent.id)

        _start(context)
        _start(context)

        assert_that(_failures(context), equal_to([(agent_id, True), (agent_id, False)]))

        _change(context, context.parent.id, failure_emailed_at=datetime.now(UTC) - timedelta(minutes=61))
        _start(context)

        assert_that(_failures(context)[-1], equal_to((agent_id, True)))


def test_a_failure_after_a_successful_start_is_emailed_within_the_hour():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        agent_ids = (context.parent.id, context.bots[0].id)
        state = ("failure_emailed_at", "unready_since", "crashed_since")
        for agent_id in agent_ids:
            _change(context, agent_id, **dict.fromkeys(state, datetime.now(UTC)))

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        for stored in (_stored(context, agent_id) for agent_id in agent_ids):
            assert_that([getattr(stored, name) for name in state], equal_to([None, None, None]))

        context.injector.get(AgentService)._record_provisioning_failure(
            _stored(context, context.parent.id), runtime_crashed_failure()
        )

        assert_that(_failures(context), equal_to([(str(context.parent.id), True)]))


def test_a_pod_that_fails_is_one_event_on_the_parent():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        _cluster_refuses(context)

        _start(context)

        assert_that([bot.status for bot in _bots(context)], equal_to([AgentStatus.ERROR, AgentStatus.ERROR]))
        assert_that(_failures(context), equal_to([(str(context.parent.id), True)]))


def test_a_bot_that_fails_alone_is_its_own_event():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        service = context.injector.get(AgentService)
        broken = context.bots[0].id
        assemble = service._assemble_agent

        def assemble_all_but_one(agent, **kwargs):
            if agent.id == broken:
                raise RuntimeError("bad bot")
            return assemble(agent, **kwargs)

        with patch.object(service, "_assemble_agent", side_effect=assemble_all_but_one):
            response = _start(context)

        assert_that(response.json()["status"], equal_to(AgentStatus.RUNNING.value), response.text)
        assert_that(_failures(context), equal_to([(str(broken), True)]))


def test_a_crash_found_on_the_agent_says_it_crashed():
    with given([*_GIVEN, _parent_with_bots(status=AgentStatus.RUNNING)]) as context:
        context.injector.get(AgentService)._record_provisioning_failure(
            _stored(context, context.parent.id), runtime_crashed_failure()
        )

        stored = _stored(context, context.parent.id)
        assert_that((stored.status, stored.last_error_code), equal_to((AgentStatus.ERROR, "RUNTIME_CRASHED")))
        assert_that(_events(context)[0].payload, has_entries(failure_code="RUNTIME_CRASHED"))


def test_a_failure_during_an_update_or_a_move_raises_nothing_yet():
    for running in (
        {"managed_update_heartbeat_at": datetime.now(UTC)},
        {"storage_move_step": StorageMoveStep.STARTING},
    ):
        with given([*_GIVEN, _parent_with_bots(1)]) as context:
            _change(context, context.parent.id, pinned_runtime_image="runtime:old", **running)
            service = context.injector.get(AgentService)

            for agent_id in (context.parent.id, context.bots[0].id):
                service._record_provisioning_failure(_stored(context, agent_id), RuntimeError("no"))

            stored = _stored(context, context.parent.id)
            assert_that((stored.status, stored.pinned_runtime_image), equal_to((AgentStatus.ERROR, "runtime:old")))
            assert_that(_events(context), empty())


def test_a_model_cut_off_sends_one_failure_per_agent_and_marks_the_stop_as_a_failure():
    with given(_GIVEN) as context:
        parent = _running(context, "Parent")
        bot = _running(context, "Bot", parent=parent, slot=1)
        _close_openrouter_to_acme(context)

        context.injector.get(AgentModelCutoffService).stop_cut_off(lambda _: SWEEP_ACTOR, restart=False)

        assert_that(_failures(context), contains_inanyorder((str(parent), True), (str(bot), True)))
        (stopped,) = _events(context, AGENT_STOPPED)
        assert_that(stopped.payload, has_entries(agent_id=str(parent), new_status=AgentStatus.ERROR.value))


def test_a_bot_cut_off_while_its_parent_is_stopped_is_reported():
    with given(_GIVEN) as context:
        there_is_an_agent(name="Parent")(context)
        bot = _running(context, "Bot", parent=context.agent.id, slot=1)
        _close_openrouter_to_acme(context)

        context.injector.get(AgentModelCutoffService).stop_cut_off(lambda _: SWEEP_ACTOR, restart=False)

        assert_that(_failures(context), equal_to([(str(bot), True)]))


def _failure_emails(context, agent_id: UUID, organization_id: UUID | None = None) -> list[tuple[str, bool]]:
    recipients = context.injector.get(AgentFailureEmailHandler).recipients(
        agent_id, organization_id or context.organization.id
    )
    return [(recipient.email, recipient.through_bot) for recipient in recipients]


@pytest.mark.parametrize(
    ("role", "access", "emailed"),
    [
        (OrganizationRole.MEMBER, {}, False),
        (OrganizationRole.MEMBER, {"general_access_role_id": AGENT_VIEWER_ROLE_ID}, True),
        (OrganizationRole.ADMIN, {}, True),
    ],
)
def test_a_creator_is_emailed_only_while_they_can_read_the_agent(role, access, emailed):
    with given(_GIVEN) as context:
        creator_id = uuid4()
        there_is_a_user(id=creator_id, email="creator@example.com", role=role)(context)
        there_is_an_agent(created_by_user_id=creator_id)(context)
        _change(context, context.agent.id, **access)

        assert_that(
            _failure_emails(context, context.agent.id), equal_to([("creator@example.com", False)] if emailed else [])
        )


def test_a_shared_failure_reaches_bot_owners_once_and_never_someone_who_left():
    with given(_GIVEN) as context:
        owner_id, owner_email = context.user.id, context.user.email
        left_id, bot_owner_id, bot_owner_membership = uuid4(), uuid4(), uuid4()
        there_is_a_user(id=left_id, email="left@example.com", role=OrganizationRole.MEMBER)(context)
        there_is_a_user(
            id=bot_owner_id,
            email="bot-owner@example.com",
            role=OrganizationRole.MEMBER,
            organization_user_id=bot_owner_membership,
        )(context)
        there_is_an_agent(name="Parent", created_by_user_id=left_id)(context)
        parent = context.agent
        with _session(context) as session:
            members = select(OrganizationUser)
            owner_membership = session.exec(members.where(col(OrganizationUser.user_id) == owner_id)).one().id
            session.delete(session.exec(members.where(col(OrganizationUser.user_id) == left_id)).one())
            session.commit()
        there_is_agent_access(owner_membership, parent.id, AGENT_OWNER_ROLE_ID)(context)
        for slot in (1, 2):
            there_is_an_agent(
                name=f"Bot {slot}", created_by_user_id=owner_id, parent_agent_id=parent.id, bot_slot=slot
            )(context)
            there_is_agent_access(bot_owner_membership, context.agent.id, AGENT_OWNER_ROLE_ID)(context)

        assert_that(_failure_emails(context, parent.id), equal_to([(owner_email, False)]))

        there_is_agent_access(bot_owner_membership, parent.id, AGENT_VIEWER_ROLE_ID)(context)

        assert_that(
            _failure_emails(context, parent.id), equal_to([(owner_email, False), ("bot-owner@example.com", True)])
        )
        assert_that(_failure_emails(context, parent.id, _organization(context, "Other")), empty())


def test_an_agent_starts_with_no_failure_state():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        stored = _stored(context, context.parent.id)

        assert_that((stored.failure_emailed_at, stored.unready_since, stored.crashed_since), equal_to((None,) * 3))
        assert_that(stored.exits_seen_until, not_none())


def _bots(context) -> list[Agent]:
    return [_stored(context, bot.id) for bot in context.bots]
