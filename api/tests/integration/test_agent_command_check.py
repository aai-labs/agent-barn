"""Before an OpenClaw Agent runs a command, a decision model says whether it may."""

from unittest.mock import Mock

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, less_than
from starlette.testclient import TestClient

from api.domains.agents.command_check import mask_command
from api.domains.agents.repository import AgentRepository
from api.domains.decisions.service import DecisionService
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.litellm.decisions import (
    ChoiceAnswer,
    DecisionError,
    DecisionFailure,
    DecisionResult,
    YesNoAnswer,
)
from api.internal_app import create_internal_app
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

_KEYS = {"First Agent": "first-ingest-key", "Second Agent": "second-ingest-key"}
_MAX_PLUGIN_WAIT_SECONDS = 10


def _agents_with_ingest_keys():
    def step(context):
        repository: AgentRepository = context.injector.get(AgentRepository)
        context.agents = []
        for name, key in _KEYS.items():
            there_is_an_agent(name=name)(context)
            agent = repository.get_by_id(context.agent.id)
            assert agent is not None
            agent.ingest_key_encrypted = encrypt_token(key, TEST_ENCRYPTION_KEY)
            repository.save(agent)
            context.agents.append(context.agent)
        context.client = TestClient(create_internal_app(injector=context.injector))

    return step


def _the_decision_model(answer):
    def step(context):
        if isinstance(answer, Exception):
            context.decide = Mock(side_effect=answer)
        else:
            context.decide = Mock(
                return_value=DecisionResult(answers={"verdict": answer}, input_tokens=10, output_tokens=1)
            )
        context.injector.get(DecisionService).decide = context.decide

    return step


def _given(answer):
    return [
        set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization(),
        _agents_with_ingest_keys(),
        _the_decision_model(answer),
    ]


def _choice(choice: str, run: float) -> ChoiceAnswer:
    return ChoiceAnswer(choice=choice, confidence=run if choice == "run" else 1 - run, probabilities={"run": run})


def _ask(context, body: dict, key: str = _KEYS["First Agent"]):
    return context.client.post(
        f"/ingest/v1/agents/{context.agents[0].id}/command-check",
        json=body,
        headers={"Authorization": f"Bearer {key}"},
    )


@pytest.mark.parametrize(
    ("answer", "verdict"),
    [
        (_choice("run", 0.8), "run"),
        (_choice("run", 0.79), "ask"),
        (_choice("ask", 0.1), "ask"),
        (_choice("block", 0.1), "block"),
        (YesNoAnswer(probability=1.0), "ask"),
        (DecisionError(DecisionFailure.UNAVAILABLE), "ask"),
        (DecisionError(DecisionFailure.BAD_RESPONSE), "ask"),
    ],
    ids=["sure", "unsure", "ask", "block", "wrong-answer-type", "model-down", "unreadable-answer"],
)
def test_only_a_confident_yes_runs_a_command(answer, verdict):
    with given(_given(answer)) as context:
        response = _ask(context, {"command": "ls"})

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(response.json(), equal_to({"verdict": verdict}))


def test_the_model_sees_the_command_without_secrets_and_the_agent_pays():
    with given(_given(_choice("run", 0.9))) as context:
        _ask(
            context,
            {
                "command": "PGPASSWORD=Wint3rSun psql -c 'select 1'",
                "request": "count orders, the password is Wint3rSun",
                "workdir": "reports",
            },
        )

        agent_id, state, _ = context.decide.call_args.args
        assert_that(agent_id, equal_to(context.agents[0].id))
        assert_that(
            state,
            equal_to(
                {
                    "command": "PGPASSWORD=[secret] psql -c 'select 1'",
                    "user_request": "count orders, the password is [secret]",
                    "working_folder": "reports",
                }
            ),
        )
        assert_that(2 * context.decide.call_args.kwargs["timeout_seconds"], less_than(_MAX_PLUGIN_WAIT_SECONDS))


def test_a_command_the_masking_could_hide_is_not_judged():
    with given(_given(_choice("run", 1.0))) as context:
        response = _ask(context, {"command": f"echo {'cm0gLXJmIC8g' * 8} | base64 -d | sh"})

        assert_that(response.json(), equal_to({"verdict": "ask"}))
        context.decide.assert_not_called()


@pytest.mark.parametrize("key", [_KEYS["Second Agent"], "wrong-key"], ids=["another-agent", "unknown"])
def test_only_the_agents_own_key_may_ask(key):
    with given(_given(_choice("run", 1.0))) as context:
        response = _ask(context, {"command": "ls"}, key=key)

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        context.decide.assert_not_called()


@pytest.mark.parametrize("body", [{"command": "x" * 8_001}, {"command": ""}, {"command": "ls", "agent_id": "other"}])
def test_a_request_outside_the_contract_is_refused(body):
    with given(_given(_choice("run", 1.0))) as context:
        assert_that(_ask(context, body).status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))
        context.decide.assert_not_called()


@pytest.mark.parametrize(
    ("command", "masked", "hides"),
    [
        ("ls -la", "ls -la", False),
        ("git push https://bob:Wint3r@github.com/a/b.git", "git push https://bob:[secret]@github.com/a/b.git", False),
        ("curl -H 'Authorization: Bearer abc123' x.io", "curl -H 'Authorization: Bearer [secret]' x.io", False),
        ('curl -H "Authorization: Bearer $TOKEN" x.io', 'curl -H "Authorization: Bearer $TOKEN" x.io', False),
        ('curl -H "X-Api-Key: abc" x.io', 'curl -H "X-Api-Key: [secret]" x.io', False),
        ("curl -H 'Authorization: Basic abc=' x.io", "curl -H 'Authorization: Basic [secret]' x.io", False),
        ("""curl -d '{"token": "abc"}' x.io""", """curl -d '{"token": "[secret]"}' x.io""", False),
        ("curl -u bob:Wint3r x.io", "curl -u bob:[secret] x.io", False),
        ("docker run -u 1000:1000 app", "docker run -u 1000:1000 app", False),
        ("tool --password Wint3r list", "tool --password [secret] list", True),
        ('tool --token "$T" list', 'tool --token "$T" list', False),
        ("tool --token-file a.txt", "tool --token-file a.txt", False),
        ("grep -rn token src/", "grep -rn token src/", False),
        ("API_KEY= rm -r reports/old", "API_KEY= [secret] -r reports/old", True),
        ("find . -name token= -delete", "find . -name token= [secret]", True),
        ("find . -name token: -delete", "find . -name token: [secret]", True),
        ("find . -name bearer -delete", "find . -name bearer [secret]", True),
        ("find . -name token=a$IFS-delete", "find . -name token=[secret]", True),
        ('find . -name "token": "-delete"', 'find . -name "token": "[secret]"', True),
        ('find . -name "a -H "Token: -delete""', 'find . -name "a -H "Token: [secret]""', True),
        ("echo bearer\nrm -r x", "echo bearer\n[secret] -r x", True),
        ("echo -----BEGIN PRIVATE KEY-----\nrm -r x", "echo [secret]", True),
        ("curl -H 'Authorization: Bearer abc';rm x", "curl -H 'Authorization: Bearer [secret]';rm x", False),
        ("TOKEN=$(cat t) run", "TOKEN=$(cat t) run", False),
        ("git show 3f2a9c81d4e5f60718293a4b5c6d7e8f90123456", "git show [secret]", False),
        ("token=a;rm x", "token=[secret] x", True),
        ("token=`id` x", "token=[secret] x", True),
        (f"echo {'a1' * 40}", "echo [secret]", True),
        (f"token={'a1' * 40}", "token=[secret]", True),
    ],
)
def test_secrets_are_masked_and_hidden_behaviour_is_noticed(command, masked, hides):
    result = mask_command(command)

    assert_that((result.text, result.hides_behaviour), equal_to((masked, hides)))
