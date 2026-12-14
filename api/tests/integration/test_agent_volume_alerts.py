"""Agent volume alerts against the database (AF-543): the pass records each Agent's volume on
its row and stages one event per level reached. The decisions are covered in
`tests/unit/test_agent_volume_alerts.py`; the cluster and Prometheus are the environment
health scenarios' mocks.
"""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from hamcrest import assert_that, contains_exactly, equal_to, has_entries, none, not_none
from kubernetes.client.exceptions import ApiException
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent
from api.domains.agents.repository import AgentRepository
from api.domains.agents.volume_alerts import AgentVolumeAlertService
from api.domains.events.catalog import AGENT_VOLUME_NEARLY_FULL
from api.domains.events.models import OutboxMessage
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.integration.test_agent_settings import _AGENTS, _auth, _given
from api.tests.integration.test_environment_health import (
    _BASE_GIVEN,
    _agent_labels,
    _claim,
    _cluster,
    _GiB,
    _mounting_pod,
    _prometheus,
    _quiet_cluster,
    _two_organizations,
    _volume_gauges,
)
from api.tests.steps.agent import there_is_an_agent


def _session(context) -> Session:
    return Session(context.injector.get(PostgresRepositoryDelegate).engine)


def _agent(context, agent_id) -> Agent:
    with _session(context) as session:
        return session.exec(select(Agent).where(col(Agent.id) == agent_id)).one()


def _alerts(context) -> list[OutboxMessage]:
    with _session(context) as session:
        query = select(OutboxMessage).where(col(OutboxMessage.event_name) == AGENT_VOLUME_NEARLY_FULL)
        return list(session.exec(query).all())


def _ada_at(context, ratio: float) -> None:
    """Ada's running pod reports its volume `ratio` full; the kubelet may not be read."""
    _quiet_cluster(context)
    ada = context.ada.id
    k8s = _cluster(context)
    k8s.list_pvcs.return_value = [_claim(f"agent-{ada}", "1Gi", _agent_labels(ada))]
    k8s.list_pods.return_value = [_mounting_pod(f"agent-{ada}-0", f"agent-{ada}", _agent_labels(ada))]
    k8s.kubelet_stats_summary.side_effect = ApiException(status=403, reason="Forbidden")
    gauges = _volume_gauges(ada, size=_GiB, used=int(ratio * _GiB))
    _prometheus(context).query.side_effect = lambda promql, at: (
        gauges if "agent_volume" in promql and "last_over_time" not in promql else []
    )


def test_a_nearly_full_volume_is_recorded_and_alerted_once_for_its_organization():
    with given([*_BASE_GIVEN, _two_organizations("vol-alert-a@example.com", "vol-alert-b@example.com")]) as context:
        _ada_at(context, 0.92)
        service = context.injector.get(AgentVolumeAlertService)

        service.check_volume_alerts()
        service.check_volume_alerts()

        ada = _agent(context, context.ada.id)
        assert_that(ada.volume_used_bytes, equal_to(int(0.92 * _GiB)))
        assert_that(ada.volume_available_bytes, equal_to(_GiB - int(0.92 * _GiB)))
        assert_that(ada.volume_measured_at, not_none())
        assert_that(ada.volume_not_measured, none())
        assert_that(ada.volume_alerted_level, equal_to("critical"))
        # Cy is stopped and has no volume the cluster knows of.
        assert_that(_agent(context, context.cy.id).volume_not_measured, equal_to("not_mounted"))
        (alert,) = _alerts(context)
        assert_that(alert.organization_id, equal_to(context.acme.id))
        assert_that(
            alert.payload,
            has_entries(
                agent_id=str(context.ada.id), level="critical", used_bytes=int(0.92 * _GiB), subject_display="Ada"
            ),
        )


def test_a_volume_that_empties_rearms_and_alerts_again_when_it_fills():
    with given([*_BASE_GIVEN, _two_organizations("vol-rearm-a@example.com", "vol-rearm-b@example.com")]) as context:
        service = context.injector.get(AgentVolumeAlertService)
        for ratio in (0.8, 0.4, 0.8):
            _ada_at(context, ratio)
            service.check_volume_alerts()

        assert_that([alert.payload["level"] for alert in _alerts(context)], contains_exactly("warning", "warning"))


def test_the_pass_never_moves_when_the_agent_was_last_changed():
    # `updated_at` guards a person's saves against each other; a pass is not an edit.
    with given([*_BASE_GIVEN, _two_organizations("vol-upd-a@example.com", "vol-upd-b@example.com")]) as context:
        before = _agent(context, context.ada.id).updated_at
        _ada_at(context, 0.92)

        context.injector.get(AgentVolumeAlertService).check_volume_alerts()

        ada = _agent(context, context.ada.id)
        assert_that(ada.volume_alerted_level, equal_to("critical"))
        assert_that(ada.updated_at, equal_to(before))


def test_a_pass_that_read_an_agent_before_its_storage_move_finished_writes_nothing_back():
    with given([*_BASE_GIVEN, _two_organizations("vol-move-a@example.com", "vol-move-b@example.com")]) as context:
        _ada_at(context, 0.95)
        repository = context.injector.get(AgentRepository)
        read_before_the_move = repository.list_volume_alert_targets()
        # The move finishes between the pass's read and its write.
        repository.record_provisioned_storage(context.ada.id, 2 * _GiB)
        repository.forget_volume_state(context.ada.id)

        with patch.object(repository, "list_volume_alert_targets", return_value=read_before_the_move):
            context.injector.get(AgentVolumeAlertService).check_volume_alerts()

        ada = _agent(context, context.ada.id)
        assert_that(ada.volume_used_bytes, none())
        assert_that(ada.volume_alerted_level, none())
        assert_that(_alerts(context), equal_to([]))


def test_a_bot_is_never_recorded_by_the_pass():
    # Bots share their Agent's volume and are never measured on their own.
    with given([*_BASE_GIVEN, _two_organizations("vol-bot-a@example.com", "vol-bot-b@example.com")]) as context:
        _ada_at(context, 0.5)
        there_is_an_agent(name="Bot", organization_id=context.acme.id, parent_agent_id=context.ada.id, bot_slot=1)(
            context
        )
        bot = context.agent

        context.injector.get(AgentVolumeAlertService).check_volume_alerts()

        assert_that(_agent(context, bot.id).volume_not_measured, none())


def test_only_the_volume_columns_can_be_written_by_the_pass():
    with given([*_BASE_GIVEN, _two_organizations("vol-cols-a@example.com", "vol-cols-b@example.com")]) as context:
        with pytest.raises(ValueError, match="name"):
            context.injector.get(AgentRepository).record_volume_state(context.ada.id, name="Eve")
        assert_that(_agent(context, context.ada.id).name, equal_to("Ada"))


# --- the Agent's page --------------------------------------------------------------------


def test_an_agent_shows_how_full_its_volume_was_last_measured():
    with given([*_given(), there_is_an_agent()]) as context:
        url = f"{_AGENTS}/{context.agent.id}"
        unmeasured = context.client.get(url, headers=_auth(context)).json()
        measured_at = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
        context.injector.get(AgentRepository).record_volume_state(
            context.agent.id,
            volume_used_bytes=800,
            volume_available_bytes=200,
            volume_measured_at=measured_at,
            volume_not_measured=None,
        )
        measured = context.client.get(url, headers=_auth(context)).json()

        assert_that(
            unmeasured,
            has_entries(volume_used_bytes=None, volume_available_bytes=None, volume_measured_at=None),
        )
        assert_that(
            measured,
            has_entries(
                volume_used_bytes=800,
                volume_available_bytes=200,
                volume_measured_at="2026-12-10T09:00:00Z",
                volume_not_measured=None,
            ),
        )
