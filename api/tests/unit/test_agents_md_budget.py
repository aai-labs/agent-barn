"""The sections Agent Barn appends to every Agent's AGENTS.md stay within a budget.

OpenClaw keeps only the head and tail of a bootstrap file longer than
``OPENCLAW_BOOTSTRAP_MAX_CHARS``, so whatever the platform appends is taken from the room
a Template's own AGENTS.md has before its middle is lost. The budget plus room for a
sizeable Template must fit under that limit; a new or longer section has to fit the
budget, or the limit and the documented numbers move with it.
"""

import json
from unittest.mock import MagicMock
from uuid import UUID

from cryptography.fernet import Fernet

from api.domains.agents.aai_cli_artifacts import (
    CREDENTIAL_FREE_TOOLS,
    build_integrations_policy_md,
    build_local_tools_policy_md,
)
from api.domains.agents.builders import OPENCLAW_BOOTSTRAP_MAX_CHARS, OPENCLAW_WORKSPACE_DIR, build_config_map
from api.domains.agents.gog_artifacts import _SERVICE_GUIDE, build_gog_policy_md
from api.domains.agents.models import GoogleWorkspaceContent, SecretProvider, validate_content
from api.domains.agents.runtime_policy import build_platform_policy_md
from api.domains.custom_api.models import CustomApiConnection
from api.domains.custom_api.runtime import connect_policy_md, materialize_custom_api
from api.domains.mcp_servers import runtime as mcp_runtime
from api.domains.mcp_servers.models import OrganizationMcpServer
from api.infrastructure.crypto import encrypt_token

# Everything enabled, a browser and "Connecting an API" included, measures about 22,900 characters.
PLATFORM_SECTIONS_BUDGET = 23_000
# A production Template's own AGENTS.md has reached about 12,000 characters.
TEMPLATE_ROOM = 17_000

_AGENT_ID = UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_ORG_ID = UUID("11111111-2222-3333-4444-555555555555")
_SETTINGS_URL = f"https://agentbarn.example.com/dashboard/{_ORG_ID}/agents/{_AGENT_ID}/configuration?section=keys"


def _service_sections() -> str:
    """What AgentService appends before the builder, each in its largest form: an
    integration, every credential-free tool, a native chat Connection."""
    jira = validate_content(
        SecretProvider.JIRA,
        {"site_url": "https://example.atlassian.net", "email": "a@example.com", "api_token": "t"},
    )
    google = GoogleWorkspaceContent(
        email="team@example.com", services=list(_SERVICE_GUIDE), refresh_token="r", read_only=True
    )
    return (
        build_integrations_policy_md({SecretProvider.JIRA: jira}, frozenset({SecretProvider.JIRA}))
        + build_gog_policy_md(google, isolated=True)
        + build_local_tools_policy_md(CREDENTIAL_FREE_TOOLS)
        + build_platform_policy_md(
            workspace_dir=OPENCLAW_WORKSPACE_DIR,
            download_links=True,
            settings_url=_SETTINGS_URL,
        )
    )


def _connection_sections() -> str:
    """What AgentService appends after the builder for a parent Agent: one Custom API
    connection, one MCP server and the "Connecting an API" section."""
    key = Fernet.generate_key().decode()
    connection = CustomApiConnection(
        agent_id=_AGENT_ID,
        slug="billing",
        name="Billing",
        base_url="https://api.example.com/v1",
        credentials_encrypted=encrypt_token(json.dumps({"auth": {"type": "bearer", "token": "t"}}), key),
    )
    server = OrganizationMcpServer(
        organization_id=_ORG_ID,
        identifier="crm",
        name="CRM",
        description="Customer records.",
        url="https://mcp.example.com",
        credentials_encrypted="unused",
    )
    return (
        materialize_custom_api([connection], key, "", MagicMock()).policy_md
        + mcp_runtime.policy_md([server])
        + connect_policy_md(f"https://agentbarn.example.com/connect/{_ORG_ID}/{_AGENT_ID}", _SETTINGS_URL)
    )


def test_platform_sections_of_agents_md_stay_within_their_budget() -> None:
    config_map = build_config_map(
        _AGENT_ID,
        _ORG_ID,
        "agent-farm",
        "soul",
        "identity",
        "user",
        "tools",
        _service_sections(),
        "boot",
        "bootstrap",
        "heartbeat",
        memory_enabled=True,
        artifacts_enabled=True,
        chat_attachments=True,
        browser_enabled=True,
    )
    platform_sections = config_map.data["AGENTS.md"] + _connection_sections()

    assert len(platform_sections) <= PLATFORM_SECTIONS_BUDGET
    assert PLATFORM_SECTIONS_BUDGET + TEMPLATE_ROOM <= OPENCLAW_BOOTSTRAP_MAX_CHARS
