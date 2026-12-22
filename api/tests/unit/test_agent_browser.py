"""What an Agent's Browser setting gives its pod (docs/features/agent-browser.md)."""

from uuid import uuid4

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_key, is_not

from api.domains.agent_sizes.models import GIB, MIB, AgentSize
from api.domains.agent_storage_sizes.models import AgentStorageSize
from api.domains.agents.browser import browser_applies, browser_is_pending
from api.domains.agents.builders.browser import AGENT_BROWSER_VERSION, BROWSER_DIR
from api.domains.agents.builders.openclaw import BROWSER_SETUP_SH, START_SH, build_config_map
from api.domains.agents.models import AgentType
from api.domains.agents.restore_point_job import is_excluded


def _size(memory_limit_bytes: int) -> AgentSize:
    return AgentSize(
        name="Size",
        cpu_request_millicores=50,
        cpu_limit_millicores=500,
        memory_request_bytes=320 * MIB,
        memory_limit_bytes=memory_limit_bytes,
    )


def _storage(storage_bytes: int) -> AgentStorageSize:
    return AgentStorageSize(name="Storage", storage_bytes=storage_bytes)


@pytest.mark.parametrize(
    ("agent_type", "enabled", "memory_limit_bytes", "storage_bytes", "expected"),
    [
        (AgentType.OPENCLAW, True, 2 * GIB, 2 * GIB, True),
        (AgentType.OPENCLAW, True, 4 * GIB, 5 * GIB, True),
        # A size or storage size that shrank under the setting starts the Agent without one.
        (AgentType.OPENCLAW, True, 2 * GIB - 1, 2 * GIB, False),
        (AgentType.OPENCLAW, True, 2 * GIB, 2 * GIB - 1, False),
        (AgentType.OPENCLAW, False, 4 * GIB, 5 * GIB, False),
        # The Hermes image carries the browser, so only memory counts.
        (AgentType.HERMES, True, 2 * GIB, 1 * GIB, True),
        (AgentType.HERMES, True, 2 * GIB - 1, 5 * GIB, False),
        (AgentType.HERMES, False, 4 * GIB, 5 * GIB, False),
    ],
)
def test_a_start_gives_a_browser_only_with_it_on_and_enough_memory_and_storage(
    agent_type, enabled, memory_limit_bytes, storage_bytes, expected
):
    assert_that(
        browser_applies(agent_type, enabled, _size(memory_limit_bytes), _storage(storage_bytes)), equal_to(expected)
    )


@pytest.mark.parametrize(
    ("running", "applies", "expected"),
    [
        (None, True, False),
        (None, False, False),
        (True, True, False),
        (False, False, False),
        (False, True, True),
        (True, False, True),
    ],
)
def test_pending_only_when_a_running_pod_differs(running, applies, expected):
    assert_that(browser_is_pending(running, applies), equal_to(expected))


def _config_map(*, browser_enabled: bool):
    return build_config_map(
        uuid4(),
        uuid4(),
        "agents",
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "bootstrap",
        "heartbeat",
        openclaw_config_overlay={},
        browser_enabled=browser_enabled,
    )


def test_the_config_map_carries_the_install_script_and_instructions_only_with_a_browser():
    with_browser = _config_map(browser_enabled=True).data
    without = _config_map(browser_enabled=False).data

    assert_that(with_browser["browser-setup.sh"], equal_to(BROWSER_SETUP_SH))
    assert_that(with_browser["AGENTS.md"], contains_string("agent-browser skills get core"))
    assert_that(without, is_not(has_key("browser-setup.sh")))
    assert_that(without["AGENTS.md"], is_not(contains_string("## Browser")))


def test_the_install_script_is_pinned_and_runs_in_the_background():
    assert_that(BROWSER_SETUP_SH, contains_string(f'AGENT_BROWSER_VERSION="{AGENT_BROWSER_VERSION}"'))
    assert_that(BROWSER_SETUP_SH, is_not(contains_string("@AGENT_BROWSER_VERSION@")))
    assert_that(BROWSER_SETUP_SH, contains_string(BROWSER_DIR))
    # Backgrounded, so a first start's download never holds the gateway back.
    assert_that(START_SH, contains_string("sh /app/config/browser-setup.sh &"))
    assert START_SH.index("browser-setup.sh") < START_SH.index("exec openclaw gateway")


def test_restore_points_leave_the_reinstallable_browser_out():
    assert_that(is_excluded("browser/agent-browser/browsers/chrome", "openclaw"), equal_to(True))
    assert_that(is_excluded("workspace/browser-notes.md", "openclaw"), equal_to(False))
