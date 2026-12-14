from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import Field

from api.domains.agents.models import (
    AgentConfigurationRead,
    AgentOverrideEdit,
    AgentOverrideEditRead,
    AgentRead,
    AgentTemplateSelection,
)
from api.domains.agents.service import AgentService
from api.domains.inbound_mcp.host import current_context, mcp_tool, service

type Version = Annotated[int, Field(ge=1)]


@mcp_tool(read_only=True)
def get_agent_configuration(agent_id: UUID) -> AgentConfigurationRead:
    """Get an Agent's configuration: the active version, its Override Draft and the versions it can switch to.

    The draft's updated_at is the draft_updated_at edit_configuration needs; the Agent's updated_at (get_agent) is
    the expected_agent_updated_at select_configuration needs.
    """
    return service(AgentService).get_agent_configuration(agent_id, current_context())


@mcp_tool(read_only=False)
def edit_configuration(
    agent_id: UUID,
    draft_updated_at: datetime | None = None,
    template_name: Annotated[str | None, Field(min_length=1, max_length=255)] = None,
    description: Annotated[str | None, Field(max_length=500)] = None,
    clear_description: bool = False,
    soul_md: str | None = None,
    identity_md: str | None = None,
    user_md: str | None = None,
    tools_md: str | None = None,
    agents_md: str | None = None,
    boot_md: str | None = None,
    bootstrap_md: str | None = None,
    heartbeat_md: str | None = None,
    publish: bool = False,
) -> AgentOverrideEditRead:
    """Edit an Agent's Override Draft, creating it from the active configuration if there is none.

    Only the fields you pass change; clear_description removes the description. Once a draft exists, pass its
    updated_at from get_agent_configuration as draft_updated_at. With publish, the draft becomes a new override
    version; it applies only after stop_agent, select_configuration with that version, and start_agent.
    """
    if clear_description and description is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pass description or clear_description, not both",
        )
    fields = {
        "draft_updated_at": draft_updated_at,
        "template_name": template_name,
        "description": description,
        "soul_md": soul_md,
        "identity_md": identity_md,
        "user_md": user_md,
        "tools_md": tools_md,
        "agents_md": agents_md,
        "boot_md": boot_md,
        "bootstrap_md": bootstrap_md,
        "heartbeat_md": heartbeat_md,
    }
    changes: dict[str, datetime | str | None] = {key: value for key, value in fields.items() if value is not None}
    if clear_description:
        changes["description"] = None
    edit = AgentOverrideEdit.model_validate({**changes, "publish": publish})
    return service(AgentService).edit_agent_override(agent_id, edit, current_context())


@mcp_tool(read_only=False)
def select_configuration(
    agent_id: UUID,
    selection_type: Literal["platform", "organization", "override"],
    expected_agent_updated_at: datetime,
    template_key: Annotated[str | None, Field(min_length=1, max_length=255)] = None,
    template_version: Version | None = None,
    override_version: Version | None = None,
) -> AgentRead:
    """Switch a stopped Agent to another configuration version; it applies at its next start.

    Use override_version for "override", or template_key and template_version for "platform" or "organization".
    """
    selection = AgentTemplateSelection(
        selection_type=selection_type,
        template_key=template_key,
        template_version=template_version,
        override_version=override_version,
        expected_agent_updated_at=expected_agent_updated_at,
    )
    return service(AgentService).select_agent_template(agent_id, selection, current_context())
