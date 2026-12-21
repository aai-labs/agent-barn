"""When an Agent's Browser setting gives it a browser. See docs/features/agent-browser.md."""

from __future__ import annotations

from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict

from api.domains.agent_sizes.models import AgentSize
from api.domains.agent_storage_sizes.models import AgentStorageSize
from api.domains.agents.models import AgentType

# An OpenClaw gateway idles near 240MiB and Chrome with two real pages measured 573MiB in-pod,
# which a 1Gi limit cannot hold alongside V8's heap. Live Hermes Agents peaked at 381-659MiB and
# Chrome added about 500MiB, which comes to the same rule.
BROWSER_MIN_MEMORY_LIMIT_BYTES = 2 * 1024**3

# agent-browser and Chrome take about 440MB of the volume, which on 1Gi leaves the Agent's own
# files about as much again. Chrome's profile and cache stay off the volume, in /tmp. OpenClaw
# only: see browser_uses_volume.
BROWSER_MIN_STORAGE_BYTES = 2 * 1024**3


class AgentBrowserChoice(PydanticBaseModel):
    """Turn Browser on or off; it applies at the Agent's next start."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


def size_holds_browser(size: AgentSize) -> bool:
    return size.memory_limit_bytes >= BROWSER_MIN_MEMORY_LIMIT_BYTES


def browser_uses_volume(agent_type: AgentType) -> bool:
    """OpenClaw installs agent-browser and Chrome onto the volume; the Hermes image carries both."""
    return agent_type == AgentType.OPENCLAW


def storage_holds_browser(agent_type: AgentType, storage_size: AgentStorageSize) -> bool:
    return not browser_uses_volume(agent_type) or storage_size.storage_bytes >= BROWSER_MIN_STORAGE_BYTES


def browser_applies(
    agent_type: AgentType, browser_enabled: bool, size: AgentSize, storage_size: AgentStorageSize
) -> bool:
    """Whether a start gives the Agent a browser: Browser on, and enough memory and storage.

    A size or storage size that shrank under the setting (a Platform Administrator's override,
    a catalog edit, a new default) starts the Agent without one rather than into an OOM kill
    or a full volume.
    """
    return browser_enabled and size_holds_browser(size) and storage_holds_browser(agent_type, storage_size)


def browser_is_pending(running_browser: bool | None, applies: bool) -> bool:
    """A running pod started with or without the browser, and a start now would differ."""
    return running_browser is not None and running_browser != applies
