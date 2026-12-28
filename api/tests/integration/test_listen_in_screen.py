"""A decision model screens unaddressed messages in a Listen-in channel before the Agent takes a turn."""

from unittest.mock import Mock

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_key
from prometheus_client import REGISTRY
from starlette.testclient import TestClient

from api.domains.agents.repository import AgentRepository
from api.domains.decisions.service import DecisionService
from api.domains.templates.models import AgentTemplate
from api.domains.templates.repository import TemplateRepository
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.litellm.decisions import (
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionError,
    DecisionFailure,
    DecisionResult,
)
from api.internal_app import create_internal_app
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

_KEY = "test-ingest-key-abc"
_DESCRIPTION = "Platform engineering assistant. Knows Kubernetes and Postgres."
_BODY = {
    "message": {"sender": "sam", "text": "probably Sydney, since it's the capital of Australia"},
    "recent_messages": [
        {"sender": "sam", "text": "planning the offsite in Australia next spring"},
        {"sender": "lee", "text": "nice, which city?"},
    ],
}


def _choice(choice: str, confidence: float, **probabilities: float) -> ChoiceAnswer:
    return ChoiceAnswer(choice=choice, confidence=confidence, probabilities=probabilities)


def _an_agent_with_an_ingest_key():
    def step(context):
        there_is_an_agent(name="Odin")(context)
        repository: AgentRepository = context.injector.get(AgentRepository)
        agent = repository.get_by_id(context.agent.id)
        assert agent is not None
        agent.ingest_key_encrypted = encrypt_token(_KEY, TEST_ENCRYPTION_KEY)
        repository.save(agent)
        templates: TemplateRepository = context.injector.get(TemplateRepository)
        template = templates.get_pinned_template(agent)
        assert isinstance(template, AgentTemplate)
        template.description = _DESCRIPTION
        templates.save_template(template)
        context.client = TestClient(create_internal_app(injector=context.injector))

    return step


def _the_decision_model(answer: ChoiceAnswer | Exception):
    def step(context):
        if isinstance(answer, Exception):
            context.decide = Mock(side_effect=answer)
        else:
            result = DecisionResult(answers={"speak": answer}, input_tokens=10, output_tokens=1)
            context.decide = Mock(return_value=result)
        context.injector.get(DecisionService).decide = context.decide

    return step


def _given(answer: ChoiceAnswer | Exception):
    return [
        set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization(),
        _an_agent_with_an_ingest_key(),
        _the_decision_model(answer),
    ]


def _screen(context, body=None, key: str = _KEY):
    return context.client.post(
        f"/ingest/v1/agents/{context.agent.id}/listen-in/screen",
        json=_BODY if body is None else body,
        headers={"Authorization": f"Bearer {key}"},
    )


def test_the_agent_speaks_with_the_models_reason():
    with given(_given(_choice("correction", 0.95, stay_silent=0.02, correction=0.96, risk=0.02))) as context:
        response = _screen(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), equal_to({"speak": True, "reason": "correction"}))


def test_the_agent_stays_silent_when_the_model_says_so():
    with given(_given(_choice("stay_silent", 0.9, stay_silent=0.92, unanswered_question=0.08))) as context:
        response = _screen(context)

        assert_that(response.json(), equal_to({"speak": False, "reason": None}))


def test_the_reasons_to_speak_count_together_against_silence():
    # Silence is the single likeliest answer, but most of the probability is on speaking.
    answer = _choice("stay_silent", 0.4, stay_silent=0.4, risk=0.35, correction=0.25)
    with given(_given(answer)) as context:
        response = _screen(context)

        assert_that(response.json(), equal_to({"speak": True, "reason": "risk"}))


def test_a_missing_probability_for_silence_falls_back_to_the_models_confidence():
    with given(_given(_choice("stay_silent", 0.8))) as context:
        response = _screen(context)

        assert_that(response.json(), equal_to({"speak": False, "reason": None}))


def test_the_model_reads_the_agent_the_room_and_the_message_billed_to_the_agent():
    with given(_given(_choice("correction", 0.9, stay_silent=0.1, correction=0.9))) as context:
        _screen(context)

        agent_id, state, questions = context.decide.call_args.args
        assert_that(agent_id, equal_to(context.agent.id))
        assert_that(
            state,
            has_entries(
                agent=equal_to({"name": "Odin", "description": _DESCRIPTION}),
                recent_messages_oldest_first=equal_to(
                    ["sam: planning the offsite in Australia next spring", "lee: nice, which city?"]
                ),
                latest_message=equal_to(_BODY["message"]),
            ),
        )
        assert_that(questions, has_key("speak"))
        assert_that(isinstance(questions["speak"], ChoiceQuestion), equal_to(True))
        assert_that(
            set(questions["speak"].options),
            equal_to({"stay_silent", "correction", "missing_context", "risk", "unanswered_question"}),
        )


def _shadow_count(screen: str, reason: str, posted: str) -> float:
    labels = {"screen": screen, "reason": reason, "posted": posted}
    return REGISTRY.get_sample_value("agentbarn_listen_in_shadow_total", labels) or 0.0


@pytest.mark.parametrize(
    ("answer", "posted", "labels"),
    [
        (_choice("correction", 0.9, stay_silent=0.1, correction=0.9), True, ("speak", "correction", "true")),
        (_choice("stay_silent", 0.9, stay_silent=0.9), True, ("silent", "", "true")),
        (_choice("stay_silent", 0.9, stay_silent=0.9), False, ("silent", "", "false")),
        (DecisionError(DecisionFailure.UNAVAILABLE), False, ("none", "", "false")),
    ],
    ids=["agree to speak", "silent but the turn posted", "agree to stay silent", "no decision"],
)
def test_a_shadow_report_counts_the_screen_against_what_the_turn_did(answer, posted, labels):
    with given(_given(answer)) as context:
        before = _shadow_count(*labels)
        response = _screen(context, body={**_BODY, "shadow": {"posted": posted, "message_id": "1712.0001"}})

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(_shadow_count(*labels) - before, equal_to(1.0))


def test_a_screen_without_a_shadow_report_counts_nothing():
    with given(_given(_choice("correction", 0.9, stay_silent=0.1, correction=0.9))) as context:
        before = _shadow_count("speak", "correction", "true") + _shadow_count("speak", "correction", "false")
        _screen(context)

        after = _shadow_count("speak", "correction", "true") + _shadow_count("speak", "correction", "false")
        assert_that(after, equal_to(before))


def test_the_screen_gives_the_model_only_a_few_seconds():
    with given(_given(_choice("correction", 0.9, correction=0.9))) as context:
        _screen(context)

        assert_that(context.decide.call_args.kwargs["timeout_seconds"], equal_to(5.0))


def test_nothing_is_decided_when_the_model_fails():
    with given(_given(DecisionError(DecisionFailure.BUDGET_EXCEEDED))) as context:
        response = _screen(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), equal_to({"speak": None, "reason": None}))


def test_another_agents_key_is_refused_and_nothing_is_asked():
    with given(_given(_choice("correction", 0.9, correction=0.9))) as context:
        response = _screen(context, key="wrong-key")

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        context.decide.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [
        {**_BODY, "agent_id": "someone-else"},
        {**_BODY, "message": {"sender": "sam", "text": ""}},
        {**_BODY, "recent_messages": [{"sender": "x", "text": "hi"}] * 31},
    ],
    ids=["unknown field", "empty message", "too many recent messages"],
)
def test_malformed_requests_are_refused_and_nothing_is_asked(body):
    with given(_given(_choice("correction", 0.9, correction=0.9))) as context:
        response = _screen(context, body=body)

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        context.decide.assert_not_called()
