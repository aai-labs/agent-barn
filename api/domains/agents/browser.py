"""When an Agent's Browser setting gives it a browser. See docs/features/agent-browser.md."""

from __future__ import annotations

from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict

from api.domains.agent_sizes.models import AgentSize
from api.domains.agents.models import AgentType

# A gateway idles near 240MiB and Chrome with two real pages measured 573MiB in-pod, which a
# 1Gi limit cannot hold alongside V8's heap.
BROWSER_MIN_MEMORY_LIMIT_BYTES = 2 * 1024**3


class AgentBrowserChoice(PydanticBaseModel):
    """Turn Browser on or off; it applies at the Agent's next start."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


def size_holds_browser(size: AgentSize) -> bool:
    return size.memory_limit_bytes >= BROWSER_MIN_MEMORY_LIMIT_BYTES


def browser_applies(agent_type: AgentType, browser_enabled: bool, size: AgentSize) -> bool:
    """Whether a start gives the Agent a browser: Browser on, OpenClaw, and enough memory.

    A size that shrank under the setting (a Platform Administrator's override, a catalog
    edit, a new default) starts the Agent without one rather than into an OOM kill.
    """
    return browser_enabled and agent_type == AgentType.OPENCLAW and size_holds_browser(size)


def browser_is_pending(running_browser: bool | None, applies: bool) -> bool:
    """A running pod started with or without the browser, and a start now would differ."""
    return running_browser is not None and running_browser != applies
