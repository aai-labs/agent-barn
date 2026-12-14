from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

from api.domains.agents.aai_cli_artifacts import (
    CREDENTIAL_FREE_TOOLS,
    build_integrations_policy_md,
    build_local_tools_policy_md,
)
from api.domains.agents.builders import HERMES_BOOTLOADER_FOOTER
from api.domains.agents.builders.artifacts import artifact_instructions
from api.domains.agents.builders.memory import MEMORY_TOOL_INSTRUCTIONS
from api.domains.agents.builders.tasks import TASK_TOOL_INSTRUCTIONS
from api.domains.agents.builders.workflows import WORKFLOW_TOOL_INSTRUCTIONS
from api.domains.agents.gog_artifacts import build_gog_policy_md
from api.domains.agents.models import GoogleWorkspaceContent, JiraContent, SecretProvider
from api.domains.agents.runtime_policy import build_platform_policy_md
from api.domains.custom_api.runtime import CUSTOM_API_USAGE, connect_policy_md
from api.domains.mcp_servers.models import OrganizationMcpServer
from api.domains.mcp_servers.runtime import policy_md as mcp_servers_policy_md

SETTINGS_LINK = "[Integrations settings link]"
CONNECT_LINK = "[link to add an API connection]"
SAMPLE_WORKSPACE = "/workspace"
SAMPLE_GOOGLE_SERVICES = ["gmail", "calendar", "drive", "sheets"]
REFUSED_ACCESS_START = "If an aai-cli command fails with `rate_limited`"

EVERY_AGENT = "Every Agent."
SCHEDULED_RUNS = "Every Agent, in scheduled runs only."
WITH_INTEGRATION = "Agents with an integration such as Jira or GitHub."
WITH_MEMORY = "Agents with Agent Memory switched on."


@dataclass(frozen=True)
class PlatformRule:
    id: str
    applies: str
    statement: str
    text: str


@lru_cache
def platform_rules() -> tuple[PlatformRule, ...]:
    policy = build_platform_policy_md(workspace_dir=SAMPLE_WORKSPACE, download_links=True, settings_url=SETTINGS_LINK)
    integrations = build_integrations_policy_md(
        {
            SecretProvider.JIRA: JiraContent(
                site_url="https://example.atlassian.net", email="team@example.com", api_token="unused"
            )
        },
        frozenset({SecretProvider.JIRA}),
    )
    google = build_gog_policy_md(
        GoogleWorkspaceContent(email="team@example.com", services=SAMPLE_GOOGLE_SERVICES, refresh_token="unused"),
        isolated=True,
    )
    mcp_servers = mcp_servers_policy_md(
        [
            OrganizationMcpServer(
                organization_id=UUID(int=0),
                identifier="crm",
                name="CRM",
                description="Customer records.",
                url="https://mcp.example.com",
                credentials_encrypted="unused",
            )
        ]
    )
    return (
        PlatformRule(
            "chat-commands",
            EVERY_AGENT,
            "Agents do not mention or explain chat commands such as /help.",
            _part(policy, "## Chat Commands", "\n## Working with people"),
        ),
        PlatformRule(
            "plain-replies",
            EVERY_AGENT,
            "Agents keep replies short and in plain words, without commands, logs, schedule codes or internal IDs "
            "unless someone asks.",
            _part(policy, "- Lead with the answer, the result", "**Put long work in a file.**"),
        ),
        PlatformRule(
            "long-work",
            "Agents that can send files or have artifact storage.",
            "Agents that can send files give long answers as a file, with a short summary in chat.",
            _part(policy, "**Put long work in a file.**", "**Ask or act.**"),
        ),
        PlatformRule(
            "one-question",
            EVERY_AGENT,
            "Agents ask one question at a time when a request is unclear. A short list is used only for first-time "
            "setup.",
            _part(policy, "- If the request is unclear in a way", "- If the gap is small"),
        ),
        PlatformRule(
            "small-gaps",
            EVERY_AGENT,
            "When a small detail is missing, Agents state an assumption and go ahead.",
            _part(policy, "- If the gap is small", "**Credentials.**"),
        ),
        PlatformRule(
            "credentials",
            EVERY_AGENT,
            "Agents never ask for, accept, use or keep credentials in chat.",
            _part(policy, "- Never ask for a password, token or API key in chat", "\n## Role Scope"),
        ),
        PlatformRule(
            "role-scope",
            EVERY_AGENT,
            "Agents decline requests that do not serve the job their Role describes.",
            _part(policy, "## Role Scope", "\n## Scheduled runs"),
        ),
        PlatformRule(
            "scheduled-silence",
            SCHEDULED_RUNS,
            "Scheduled runs with nothing to send reply NO_REPLY. Any other text is posted to the channel.",
            _part(policy, "A scheduled run's final response is delivered", "Instructions may tell a scheduled run"),
        ),
        PlatformRule(
            "scheduled-delivery",
            SCHEDULED_RUNS,
            "The final response of a scheduled run is the message that gets delivered.",
            _part(policy, "Instructions may tell a scheduled run"),
        ),
        PlatformRule(
            "sending-files",
            "Agents with a native Slack, Discord or Telegram Connection.",
            "Agents connected to Slack, Discord or Telegram attach the files they produce to the same reply.",
            _part(policy, "## Sending Files", "\n## Chat Commands"),
        ),
        PlatformRule(
            "tasks",
            EVERY_AGENT,
            "Agents record their work as Tasks and do not mention Tasks unless asked.",
            _part(TASK_TOOL_INSTRUCTIONS, "## Tasks"),
        ),
        PlatformRule(
            "workflows",
            EVERY_AGENT,
            "Agents propose workflows and runs, and a person confirms them.",
            _part(WORKFLOW_TOOL_INSTRUCTIONS, "## Workflows"),
        ),
        PlatformRule(
            "artifact-links",
            "Agents with artifact storage.",
            "Agents with artifact storage send a download link only when someone asks for one or attaching a file "
            "fails.",
            _part(artifact_instructions(True), "## Files and download links"),
        ),
        PlatformRule(
            "organization-memory",
            WITH_MEMORY,
            "Agents with Agent Memory save to Organization Memory only when someone asks for an organization-wide save.",
            _part(MEMORY_TOOL_INSTRUCTIONS, "## Organization Memory", "\n## Recall before"),
        ),
        PlatformRule(
            "memory-recall",
            WITH_MEMORY,
            "Agents with Agent Memory search it before saying they do not know a fact.",
            _part(MEMORY_TOOL_INSTRUCTIONS, "## Recall before"),
        ),
        PlatformRule(
            "integrations",
            WITH_INTEGRATION,
            "Agents with an integration such as Jira or GitHub reach it only through the integration tool, never "
            "through a browser or direct web calls.",
            _part(integrations, "These integrations are pre-configured.", REFUSED_ACCESS_START),
        ),
        PlatformRule(
            "refused-access",
            WITH_INTEGRATION,
            "When an integration such as Jira or GitHub refuses access, Agents stop, say which one refused and share "
            "the Integrations settings link.",
            _part(integrations, REFUSED_ACCESS_START),
        ),
        PlatformRule(
            "spreadsheets",
            "Agents with the Excel Skill.",
            "Agents with the Excel Skill build and edit spreadsheets only with the spreadsheet tool.",
            _part(build_local_tools_policy_md(CREDENTIAL_FREE_TOOLS), "## Local file tools"),
        ),
        PlatformRule(
            "google-workspace",
            "Agents with Google Workspace.",
            "Agents with Google Workspace use the connected Google account and never ask people to sign in to Google.",
            _part(google, "## Google Workspace"),
        ),
        PlatformRule(
            "mcp-servers",
            "Agents with an MCP server.",
            "Agents with an MCP server use it as a tool and do not retry one that was removed.",
            _part(mcp_servers, "## MCP servers"),
        ),
        PlatformRule(
            "custom-api",
            "Agents with a Custom API connection.",
            "Agents with a Custom API connection call the API only through it and never read its credentials.",
            CUSTOM_API_USAGE.strip(),
        ),
        PlatformRule(
            "connecting-api",
            "Every Agent that is not a Bot.",
            "Agents send people a link to connect an API and never handle its credential in chat.",
            _part(connect_policy_md(CONNECT_LINK, SETTINGS_LINK), "## Connecting an API"),
        ),
        PlatformRule(
            "hermes-files",
            "Agents on the Hermes runtime.",
            "Agents on the Hermes runtime read their startup files and use the memory locations Agent Barn sets up.",
            HERMES_BOOTLOADER_FOOTER.strip().removeprefix("---").strip(),
        ),
    )


def _part(text: str, start: str, end: str | None = None) -> str:
    begin = text.index(start)
    return text[begin : text.index(end, begin) if end else None].strip()
