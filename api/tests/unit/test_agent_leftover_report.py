"""The leftover report's rules: which objects are an Agent's, and the verdict on each Agent."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from hamcrest import assert_that, contains_string, equal_to, none

from api.domains.agents.leftover_report import (
    MAX_LOGGED_IDS,
    AgentObjects,
    LeftoverReport,
    ObjectKind,
    Verdict,
    agent_id_of,
    classify,
)
from api.domains.agents.models import Agent, AgentStatus

NOW = datetime(2026, 12, 29, 4, 37, tzinfo=UTC)
AGENT_ID = UUID("0193f6a2-1b2c-7d3e-8f40-123456789abc")
NAME = f"agent-{AGENT_ID}"


def _ago(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


def _objects(*ages_in_minutes: float | None) -> AgentObjects:
    kinds = list(ObjectKind)
    return AgentObjects(
        AGENT_ID,
        {kinds[i]: None if age is None else _ago(age) for i, age in enumerate(ages_in_minutes)},
    )


def _row(
    *,
    deleted_minutes_ago: float | None = None,
    parent: Agent | None = None,
    status: AgentStatus = AgentStatus.STOPPED,
) -> Agent:
    return Agent(
        id=AGENT_ID if parent is None else uuid4(),
        organization_id=uuid4(),
        name="Agent",
        status=status,
        deleted_at=None if deleted_minutes_ago is None else _ago(deleted_minutes_ago),
        parent_agent_id=parent.id if parent is not None else None,
    )


def test_an_object_named_and_labelled_for_an_agent_is_that_agents():
    assert_that(agent_id_of(NAME, {"app": NAME, "agentbarn.io/component": "agent"}), equal_to(AGENT_ID))


def test_an_older_object_with_only_its_app_label_is_still_the_agents():
    assert_that(agent_id_of(NAME, {"app": NAME, "agentfarm.io/component": "agent"}), equal_to(AGENT_ID))


@pytest.mark.parametrize(
    ("name", "labels"),
    [
        (NAME, {}),
        (NAME, {"app": "agent-other"}),
        (NAME, {"app": NAME, "agentbarn.io/component": "restore-point"}),
        ("agent-not-a-uuid", {"app": "agent-not-a-uuid"}),
        ("agentbarn-api", {"app": "agentbarn-api"}),
        (None, None),
    ],
)
def test_anything_else_is_not_an_agents_object(name, labels):
    assert_that(agent_id_of(name, labels), none())


def test_a_live_agent_is_kept_whatever_its_objects():
    assert_that(classify(_objects(1), _row(), None, None, NOW), equal_to(Verdict.LIVE))


def test_a_deleted_agents_objects_are_leftovers():
    verdict = classify(_objects(60, 45), _row(deleted_minutes_ago=20), None, None, NOW)
    assert_that(verdict, equal_to(Verdict.LEFTOVER))


@pytest.mark.parametrize("object_ages", [(29, 120), (120, None)])
def test_an_object_too_new_or_of_unknown_age_waits_for_a_later_pass(object_ages):
    verdict = classify(_objects(*object_ages), _row(deleted_minutes_ago=60), None, None, NOW)
    assert_that(verdict, equal_to(Verdict.TOO_NEW))


def test_a_deletion_too_new_waits_for_a_later_pass():
    verdict = classify(_objects(60), _row(deleted_minutes_ago=14), None, None, NOW)
    assert_that(verdict, equal_to(Verdict.TOO_NEW))


@pytest.mark.parametrize(
    ("object_minutes", "proof_minutes", "verdict"),
    [(30, 15, Verdict.LEFTOVER), (29.9, 15, Verdict.TOO_NEW), (30, 14.9, Verdict.TOO_NEW)],
)
def test_objects_and_proof_count_from_exactly_their_minimum_age(object_minutes, proof_minutes, verdict):
    row = _row(deleted_minutes_ago=proof_minutes)
    assert_that(classify(_objects(object_minutes), row, None, None, NOW), equal_to(verdict))


def test_no_row_but_a_deletion_event_is_proof():
    assert_that(classify(_objects(60), None, None, _ago(20), NOW), equal_to(Verdict.LEFTOVER))
    assert_that(classify(_objects(60), None, None, _ago(10), NOW), equal_to(Verdict.TOO_NEW))


def test_no_row_and_no_event_is_no_proof():
    assert_that(classify(_objects(60), None, None, None, NOW), equal_to(Verdict.NO_PROOF))


def test_a_deleted_bot_of_a_running_parent_is_kept():
    parent = _row(status=AgentStatus.RUNNING)
    bot = _row(deleted_minutes_ago=60, parent=parent)
    assert_that(classify(_objects(60), bot, parent, None, NOW), equal_to(Verdict.BOT_OF_RUNNING_PARENT))


@pytest.mark.parametrize(
    "parent",
    [
        _row(status=AgentStatus.STOPPED),
        _row(status=AgentStatus.ERROR),
        _row(status=AgentStatus.RUNNING, deleted_minutes_ago=60),
        None,
    ],
)
def test_a_deleted_bot_of_a_parent_not_running_is_a_leftover(parent):
    bot = _row(deleted_minutes_ago=60, parent=parent or _row())
    assert_that(classify(_objects(60), bot, parent, None, NOW), equal_to(Verdict.LEFTOVER))


def test_the_summary_counts_each_verdict_and_each_leftover_kind():
    leftover, no_proof = uuid4(), uuid4()
    report = LeftoverReport(
        verdicts={leftover: Verdict.LEFTOVER, no_proof: Verdict.NO_PROOF, uuid4(): Verdict.LIVE},
        objects={
            leftover: AgentObjects(leftover, {ObjectKind.DEPLOYMENT: _ago(60), ObjectKind.VOLUME: _ago(60)}),
            no_proof: AgentObjects(no_proof, {ObjectKind.SERVICE: _ago(60)}),
        },
        being_deleted=Counter({ObjectKind.VOLUME: 2}),
    )
    summary = report.summary()
    assert_that(summary, contains_string("3 agents with objects"))
    assert_that(summary, contains_string("live=1, bot_of_running_parent=0, too_new=0, leftover=1, no_proof=1"))
    assert_that(summary, contains_string("deployment=1, service=0, volume=1, config_map=0, secret=0"))
    assert_that(summary, contains_string("objects being deleted: deployment=0, service=0, volume=2"))
    assert_that(summary, contains_string(f"leftover agents: [{leftover}]"))
    assert_that(summary, contains_string(f"agents without proof: [{no_proof}]"))


def test_the_summary_caps_the_ids_it_lists():
    ids = [uuid4() for _ in range(MAX_LOGGED_IDS + 3)]
    report = LeftoverReport(
        verdicts=dict.fromkeys(ids, Verdict.NO_PROOF),
        objects={agent_id: AgentObjects(agent_id, {ObjectKind.SECRET: _ago(60)}) for agent_id in ids},
    )
    assert_that(report.summary(), contains_string(", and 3 more]"))
