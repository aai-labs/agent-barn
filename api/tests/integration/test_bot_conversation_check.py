"""A decision model checks whether an Agent's conversation with other bots is still useful."""

from unittest.mock import Mock

import pytest
from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, not_
from starlette.testclient import TestClient

from api.domains.agents.repository import AgentRepository
from api.domains.decisions.service import DecisionService
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.litellm.decisions import ChoiceAnswer, DecisionError, DecisionFailure, DecisionResult
from api.internal_app import create_internal_app
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

_KEY = "test-ingest-key-abc"
_MESSAGES = [
    {"role": "person", "sender": "sam", "text": "dylan, work with scanner on the open ports"},
    {"role": "bot", "sender": "scanner", "text": "Port 8080 is open on web-1. Is that expected?"},
    {"role": "agent", "text": "Yes, it serves health checks."},
    {"role": "bot", "sender": "scanner", "text": "Thanks, now check web-2"},
]
_PROGRESS = ChoiceAnswer(choice="progress", confidence=0.9, probabilities={"progress": 0.9, "finished": 0.1})


def _an_agent_with_an_ingest_key():
    def step(context):
        there_is_an_agent(name="Dylan")(context)
        repository: AgentRepository = context.injector.get(AgentRepository)
        agent = repository.get_by_id(context.agent.id)
        assert agent is not None
        agent.ingest_key_encrypted = encrypt_token(_KEY, TEST_ENCRYPTION_KEY)
        repository.save(agent)
        context.client = TestClient(create_internal_app(injector=context.injector))

    return step


def _the_decision_model(answer: ChoiceAnswer | Exception):
    def step(context):
        if isinstance(answer, Exception):
            context.decide = Mock(side_effect=answer)
        else:
            result = DecisionResult(answers={"conversation": answer}, input_tokens=10, output_tokens=1)
            context.decide = Mock(return_value=result)
        context.injector.get(DecisionService).decide = context.decide

    return step


def _given(answer: ChoiceAnswer | Exception = _PROGRESS):
    return [
        set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization(),
        _an_agent_with_an_ingest_key(),
        _the_decision_model(answer),
    ]


def _check(context, body=None, key: str = _KEY):
    return context.client.post(
        f"/ingest/v1/agents/{context.agent.id}/bot-conversation/check",
        json={"messages": _MESSAGES} if body is None else body,
        headers={"Authorization": f"Bearer {key}"},
    )


@pytest.mark.parametrize(
    ("choice", "confidence", "probabilities", "verdict"),
    [
        ("progress", 0.9, {"progress": 0.9, "finished": 0.05, "stuck": 0.05}, "progress"),
        ("finished", 0.8, {"progress": 0.1, "finished": 0.8, "stuck": 0.1}, "finished"),
        ("stuck", 0.8, {"progress": 0.1, "finished": 0.1, "stuck": 0.8}, "stuck"),
        ("stuck", 0.4, {"progress": 0.25, "finished": 0.35, "stuck": 0.4}, "stuck"),
        ("finished", 0.6, {"progress": 0.35, "finished": 0.6, "stuck": 0.05}, "progress"),
        ("stuck", 0.5, {"stuck": 0.5}, "progress"),
        ("finished", 0.9, {}, "finished"),
    ],
    ids=[
        "progress",
        "finished",
        "stuck",
        "finished and stuck count together",
        "unsure goes on",
        "a missing probability never stops",
        "only a confidence",
    ],
)
def test_the_check_stops_only_when_the_model_is_sure(choice, confidence, probabilities, verdict):
    with given(_given(ChoiceAnswer(choice=choice, confidence=confidence, probabilities=probabilities))) as context:
        response = _check(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), equal_to({"verdict": verdict}))


def test_the_model_reads_who_said_what_and_the_agent_pays():
    with given(_given()) as context:
        _check(context)

        agent_id, state, questions = context.decide.call_args.args
        assert_that(agent_id, equal_to(context.agent.id))
        assert_that(
            state,
            equal_to(
                {
                    "agent": "Dylan",
                    "earlier_messages_oldest_first": [
                        {"from": "person sam", "text": _MESSAGES[0]["text"]},
                        {"from": "bot scanner", "text": _MESSAGES[1]["text"]},
                        {"from": "the agent", "text": _MESSAGES[2]["text"]},
                    ],
                    "latest_message": {"from": "bot scanner", "text": _MESSAGES[3]["text"]},
                }
            ),
        )
        assert_that(set(questions["conversation"].options), equal_to({"progress", "finished", "stuck"}))
        assert_that(context.decide.call_args.kwargs["timeout_seconds"], equal_to(5.0))


def test_the_model_sees_which_thread_a_message_is_in_but_not_its_id():
    threads = ["1796.2", "1796.2", "1796.2", "1796.1"]
    with given(_given()) as context:
        messages = [{**message, "thread": thread} for message, thread in zip(_MESSAGES, threads, strict=True)]
        _check(context, body={"messages": messages})

        state = context.decide.call_args.args[1]
        seen = [*state["earlier_messages_oldest_first"], state["latest_message"]]
        assert_that([message["thread"] for message in seen], equal_to(["thread 1"] * 3 + ["thread 2"]))
        assert_that(str(state), not_(contains_string("1796")))


def test_nothing_is_decided_when_the_model_fails():
    with given(_given(DecisionError(DecisionFailure.UNAVAILABLE))) as context:
        response = _check(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), equal_to({"verdict": None}))


def test_another_agents_key_is_refused_and_nothing_is_asked():
    with given(_given()) as context:
        response = _check(context, key="wrong-key")

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        context.decide.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [
        {"messages": _MESSAGES, "agent_id": "someone-else"},
        {"messages": []},
        {"messages": [_MESSAGES[0]] * 30 + [_MESSAGES[3]]},
        {"messages": [{**_MESSAGES[3], "text": "x" * 2001}]},
        {"messages": [{**_MESSAGES[3], "thread": "1" * 201}]},
        {"messages": [{**_MESSAGES[3], "role": "system"}]},
        {"messages": _MESSAGES[:3]},
    ],
    ids=[
        "unknown field",
        "no messages",
        "too many",
        "too long",
        "thread too long",
        "unknown role",
        "latest is not a bot's",
    ],
)
def test_malformed_requests_are_refused_and_nothing_is_asked(body):
    with given(_given()) as context:
        response = _check(context, body=body)

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        context.decide.assert_not_called()
