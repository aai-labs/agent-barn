"""Which tools an Agent may use on a listen-in turn.

A listen-in turn is one an unmentioned message in a listen-in channel starts. By default it may
use all of the Agent's tools; an Organization's Owner or Admin can limit it to a list, and the
tool the Agent posts with always works. See docs/architecture/runtime-and-deployment.md
(Mention gating).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, field_validator

# The runtimes' own tool names: OpenClaw's (`exec`, `read`, `web_search`) and Hermes'
# (`terminal`, `web_extract`), MCP tools and plugin tools. Names a runtime doesn't have are kept
# and do nothing, because tool sets change with upgrades and MCP servers.
TOOL_NAME_PATTERN = r"^[A-Za-z0-9_.:-]{1,64}$"
MAX_ALLOWED_TOOLS = 50

ToolName = Annotated[str, Field(pattern=TOOL_NAME_PATTERN)]


class AgentListenInToolsChoice(PydanticBaseModel):
    """Limit the tools a listen-in turn may use, or allow them all; it applies at the next start."""

    model_config = ConfigDict(extra="forbid")

    #: null allows all of the Agent's tools; a list allows only those, plus the posting tool.
    allowed_tools: list[ToolName] | None

    @field_validator("allowed_tools")
    @classmethod
    def _deduplicate(cls, tools: list[str] | None) -> list[str] | None:
        if tools is None:
            return None
        unique = list(dict.fromkeys(tools))
        if len(unique) > MAX_ALLOWED_TOOLS:
            raise ValueError(f"List at most {MAX_ALLOWED_TOOLS} tools.")
        return unique


def running_listen_in_tools(allowed_tools: list[str] | None) -> dict:
    """What a start records about the tools its pod gives listen-in turns."""
    return {"allowed_tools": None if allowed_tools is None else list(allowed_tools)}


def listen_in_tools_pending(running: dict | None, allowed_tools: list[str] | None) -> bool:
    """A running pod started with other listen-in tools than the Agent has now."""
    return running is not None and running != running_listen_in_tools(allowed_tools)
