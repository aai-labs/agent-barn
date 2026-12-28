"""The call types the pinned LiteLLM logs for the calls the anomaly check leaves out of an
Agent's own work (`_NOT_AGENT_WORK_CALL_TYPES`). Should LiteLLM rename one, the check
would quietly count the platform's decisions again; this fails instead."""

import time
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from hamcrest import assert_that, equal_to

from api.domains.costs.repository import _NOT_AGENT_WORK_CALL_TYPES
from api.infrastructure.litellm.client import LiteLLMClient
from api.infrastructure.litellm.decisions import DecisionError, LiteLLMDecisionClient, YesNoQuestion
from api.tests.core.givenpy import given, then, when
from api.tests.helpers.litellm_memory_budget import MASTER_KEY, pinned_litellm_budget_is_running

pytestmark = pytest.mark.xdist_group("heavy_containers")

SERVED_MODEL = "openrouter/contract/model"


def _client(context, monkeypatch) -> LiteLLMClient:
    config = Mock()
    config.litellm_base_url = context.litellm_url
    client = LiteLLMClient(k8s=Mock(), config=config)
    monkeypatch.setattr(client, "_master_key", lambda: MASTER_KEY)
    return client


def _logged_call_types(client: LiteLLMClient, expected: int) -> list[str | None]:
    now = datetime.now(UTC)
    start, end = ((now + offset).strftime("%Y-%m-%d %H:%M:%S") for offset in (timedelta(hours=-1), timedelta(hours=1)))
    deadline = time.monotonic() + 30
    rows: list[dict] = []
    while time.monotonic() < deadline:
        rows = client.get_spend_logs_v2(start, end)["data"]
        if len(rows) >= expected:
            break
        time.sleep(0.5)
    return [row.get("call_type") for row in rows]


def test_litellm_logs_a_decision_with_a_call_type_the_anomaly_check_leaves_out(monkeypatch):
    with given([pinned_litellm_budget_is_running()]) as context:
        client = _client(context, monkeypatch)
        key = client.generate_key(str(uuid4()), "Contract Agent", str(uuid4()), models=[SERVED_MODEL])
        config = Mock()
        config.litellm_base_url = context.litellm_url

        with when("the platform asks a decision on the Agent's key"):
            try:
                LiteLLMDecisionClient(config).decide(key, SERVED_MODEL, "state", {"q": YesNoQuestion(question="Yes?")})
            except DecisionError:
                pass  # The mock model does not answer as a decision; the call is still logged.
            call_types = _logged_call_types(client, 1)

        with then("LiteLLM logs it under a call type the check leaves out"):
            left_out = [call_type for call_type in call_types if call_type in _NOT_AGENT_WORK_CALL_TYPES]
            assert_that(len(left_out), equal_to(1), f"logged call types: {call_types}")
