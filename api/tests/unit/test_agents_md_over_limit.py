"""A running OpenClaw Agent reports its AGENTS.md only once it is longer than OpenClaw reads whole."""

from uuid import uuid7

import pytest

from api.domains.agents.builders import OPENCLAW_BOOTSTRAP_MAX_CHARS
from api.domains.agents.models import Agent, AgentsMdOverLimitRead, AgentStatus, AgentType
from api.domains.agents.service import _agents_md_over_limit


def _running_openclaw_agent(chars: int) -> Agent:
    return Agent(
        id=uuid7(),
        organization_id=uuid7(),
        name="Maya",
        agent_type=AgentType.OPENCLAW,
        status=AgentStatus.RUNNING,
        running_agents_md_chars=chars,
    )


@pytest.mark.parametrize("chars", [OPENCLAW_BOOTSTRAP_MAX_CHARS - 1, OPENCLAW_BOOTSTRAP_MAX_CHARS])
def test_an_agents_md_up_to_the_limit_is_not_reported(chars: int) -> None:
    assert _agents_md_over_limit(_running_openclaw_agent(chars)) is None


def test_an_agents_md_one_character_over_the_limit_is_reported() -> None:
    chars = OPENCLAW_BOOTSTRAP_MAX_CHARS + 1

    assert _agents_md_over_limit(_running_openclaw_agent(chars)) == AgentsMdOverLimitRead(
        characters=chars, limit=OPENCLAW_BOOTSTRAP_MAX_CHARS
    )
