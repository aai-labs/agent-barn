from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from uuid import UUID


class OrganizationRole(str, Enum):
    ADMIN = "ADMIN"
    MEMBER = "MEMBER"
    OWNER = "OWNER"


class PermissionKey(str, Enum):
    ORGANIZATION_READ = "organization.read"
    ORGANIZATION_UPDATE = "organization.update"
    ORGANIZATION_DELETE = "organization.delete"
    ORGANIZATION_OWNERSHIP_TRANSFER = "organization.ownership.transfer"
    MEMBERSHIP_READ = "membership.read"
    MEMBERSHIP_INVITE = "membership.invite"
    MEMBERSHIP_ROLE_UPDATE = "membership.role.update"
    MEMBERSHIP_REMOVE = "membership.remove"
    AGENT_CREATE = "agent.create"
    AGENT_READ = "agent.read"
    AGENT_UPDATE = "agent.update"
    AGENT_DELETE = "agent.delete"
    AGENT_LIFECYCLE_MANAGE = "agent.lifecycle.manage"
    AGENT_ACCESS_MANAGE = "agent.access.manage"
    AGENT_SECRET_MANAGE = "agent.secret.manage"
    AGENT_MEMORY_MANAGE = "agent.memory.manage"
    AGENT_CONVERSATION_SHARE = "agent.conversation.share"
    MEMORY_ACCESS_MANAGE = "memory.access.manage"
    TEMPLATE_READ = "template.read"
    TEMPLATE_MANAGE = "template.manage"
    SKILL_READ = "skill.read"
    SKILL_MANAGE = "skill.manage"
    ACTIVITY_READ = "activity.read"
    COST_READ = "cost.read"
    TASK_READ = "task.read"
    LLM_BUDGET_MANAGE = "llm_budget.manage"
    AGENT_SIZE_MANAGE = "agent.size.manage"
    AGENT_BROWSER_MANAGE = "agent.browser.manage"
    AGENT_LISTEN_IN_MANAGE = "agent.listen_in.manage"
    BILLING_MANAGE = "billing.manage"
    WORKFLOW_MANAGE = "workflow.manage"
    TIER_HOLD_MANAGE = "tier_hold.manage"
    ANOMALY_READ = "anomaly.read"
    ANOMALY_MANAGE = "anomaly.manage"
    MCP_SERVER_MANAGE = "mcp_server.manage"
    SHARED_TRANSCRIPT_MANAGE = "shared_transcript.manage"
    EGRESS_READ = "egress.read"
    EGRESS_MANAGE = "egress.manage"


@dataclass(frozen=True)
class RoleSeed:
    id: UUID
    name: str


@dataclass(frozen=True)
class PermissionSeed:
    id: UUID
    key: PermissionKey


AGENT_OWNER_ROLE_ID = UUID("8f2a47ff-7caf-5ded-9027-4a16b85620b3")
AGENT_EDITOR_ROLE_ID = UUID("30e5e846-5e24-548f-a068-2505f774ce35")
AGENT_VIEWER_ROLE_ID = UUID("c7da77aa-bf9c-5626-8bad-5e0ca5159b5d")

SYSTEM_AGENT_ACCESS_ROLES: tuple[RoleSeed, ...] = (
    RoleSeed(id=AGENT_OWNER_ROLE_ID, name="OWNER"),
    RoleSeed(id=AGENT_EDITOR_ROLE_ID, name="EDITOR"),
    RoleSeed(id=AGENT_VIEWER_ROLE_ID, name="VIEWER"),
)
PERMISSIONS: tuple[PermissionSeed, ...] = (
    PermissionSeed(UUID("9652eb48-fd1c-5880-b578-4549365e17f3"), PermissionKey.ORGANIZATION_READ),
    PermissionSeed(UUID("2cae72d2-b48b-5919-9fb3-ab50b8319ea5"), PermissionKey.ORGANIZATION_UPDATE),
    PermissionSeed(UUID("aea08f54-5f04-5093-92ce-42a066b0bbce"), PermissionKey.ORGANIZATION_DELETE),
    PermissionSeed(
        UUID("1589db95-014e-5b17-8bc9-90b6187a3900"),
        PermissionKey.ORGANIZATION_OWNERSHIP_TRANSFER,
    ),
    PermissionSeed(UUID("1c7bffa3-5b36-5abc-be31-4f7aacd7252e"), PermissionKey.MEMBERSHIP_READ),
    PermissionSeed(UUID("40cade27-b0b2-5657-91ba-95ac1392ff51"), PermissionKey.MEMBERSHIP_INVITE),
    PermissionSeed(
        UUID("6f05fb49-ba9b-5082-be5b-c1e461873d5c"),
        PermissionKey.MEMBERSHIP_ROLE_UPDATE,
    ),
    PermissionSeed(UUID("20fd8db9-78c5-51bd-9377-a37f75c55649"), PermissionKey.MEMBERSHIP_REMOVE),
    PermissionSeed(UUID("601c6540-6a18-5244-b610-10a4763cf4aa"), PermissionKey.AGENT_CREATE),
    PermissionSeed(UUID("76bba6c5-b1bc-5fc2-af28-1eb57bb81fec"), PermissionKey.AGENT_READ),
    PermissionSeed(UUID("86500651-f05b-5c39-bb56-dc7dcd154cd6"), PermissionKey.AGENT_UPDATE),
    PermissionSeed(UUID("86b3798f-3409-5f7d-bbc2-2d260cfd96d1"), PermissionKey.AGENT_DELETE),
    PermissionSeed(
        UUID("61db56c3-339c-51d7-ab33-b6afbaa9fc8a"),
        PermissionKey.AGENT_LIFECYCLE_MANAGE,
    ),
    PermissionSeed(UUID("8c5ae860-1a12-52e0-8902-de39b94e8145"), PermissionKey.AGENT_ACCESS_MANAGE),
    PermissionSeed(UUID("4412d59f-4e8c-5e7e-81a9-b257f99f9dbf"), PermissionKey.AGENT_SECRET_MANAGE),
    PermissionSeed(UUID("a0a4981e-d2da-534e-9258-e7fb8e76e08e"), PermissionKey.AGENT_MEMORY_MANAGE),
    PermissionSeed(UUID("57b4d22d-71f3-4e49-9fd1-4330c6cd33e3"), PermissionKey.AGENT_CONVERSATION_SHARE),
    PermissionSeed(UUID("77c885cb-06d0-5fd3-a990-60c129c273f6"), PermissionKey.MEMORY_ACCESS_MANAGE),
    PermissionSeed(UUID("a07c3af3-17d6-53cf-841a-80d509b94de4"), PermissionKey.TEMPLATE_READ),
    PermissionSeed(UUID("7b44d5da-b324-586b-9d32-d9c49c293037"), PermissionKey.TEMPLATE_MANAGE),
    PermissionSeed(UUID("36494947-1572-5cdd-8853-79a2bdbf8c4f"), PermissionKey.SKILL_READ),
    PermissionSeed(UUID("222ab95b-f67b-5275-8139-3f601574f3e1"), PermissionKey.SKILL_MANAGE),
    PermissionSeed(UUID("3f24e385-7c5e-56f0-828c-502985376af9"), PermissionKey.ACTIVITY_READ),
    PermissionSeed(UUID("b6557147-248a-5d34-8bb2-7c51944d9ee7"), PermissionKey.COST_READ),
    PermissionSeed(UUID("cb4bbe39-bbc4-5569-b1f4-8aeefa91b419"), PermissionKey.TASK_READ),
    PermissionSeed(UUID("5d0c2b7e-8f41-5a6c-9e3d-1b7f4a2c6e90"), PermissionKey.LLM_BUDGET_MANAGE),
    PermissionSeed(UUID("bdca6a6b-54cd-5741-98ef-6cdc10cfea69"), PermissionKey.AGENT_SIZE_MANAGE),
    PermissionSeed(UUID("b7643d21-7944-46d6-9ead-0b685f7e3b80"), PermissionKey.AGENT_BROWSER_MANAGE),
    PermissionSeed(UUID("3227b4a1-8e79-452e-991a-51eaba191d01"), PermissionKey.AGENT_LISTEN_IN_MANAGE),
    PermissionSeed(UUID("9a3e6c1f-2b74-5d08-8e5a-4c7f1b2d6e33"), PermissionKey.BILLING_MANAGE),
    PermissionSeed(UUID("c3f7a1d2-6b48-5e90-8a2c-7d4e1f9b0a56"), PermissionKey.WORKFLOW_MANAGE),
    PermissionSeed(UUID("f236e2c1-a221-559e-946b-9c25232caa30"), PermissionKey.TIER_HOLD_MANAGE),
    PermissionSeed(UUID("6508f7e2-8def-5582-92bd-88cde6051e36"), PermissionKey.ANOMALY_READ),
    PermissionSeed(UUID("3daa360b-a401-5882-9d4b-f6230ed2b217"), PermissionKey.ANOMALY_MANAGE),
    PermissionSeed(UUID("9649cb6a-fc1a-51b1-9160-8b13c09de27a"), PermissionKey.MCP_SERVER_MANAGE),
    PermissionSeed(UUID("81c2b029-90f8-406e-b4eb-2f1d5a0c3c18"), PermissionKey.SHARED_TRANSCRIPT_MANAGE),
    PermissionSeed(UUID("6f5f7133-5066-45cb-a66c-4d0a852066dd"), PermissionKey.EGRESS_READ),
    PermissionSeed(UUID("cf50d4dc-1a7f-4763-b43e-ffbccb382178"), PermissionKey.EGRESS_MANAGE),
)
PERMISSION_ID_BY_KEY = {permission.key: permission.id for permission in PERMISSIONS}

_OWNER_ORGANIZATION_KEYS = frozenset(
    {
        PermissionKey.ORGANIZATION_READ,
        PermissionKey.ORGANIZATION_UPDATE,
        PermissionKey.ORGANIZATION_DELETE,
        PermissionKey.ORGANIZATION_OWNERSHIP_TRANSFER,
        PermissionKey.MEMBERSHIP_READ,
        PermissionKey.MEMBERSHIP_INVITE,
        PermissionKey.MEMBERSHIP_ROLE_UPDATE,
        PermissionKey.MEMBERSHIP_REMOVE,
        PermissionKey.AGENT_CREATE,
        PermissionKey.TEMPLATE_READ,
        PermissionKey.TEMPLATE_MANAGE,
        PermissionKey.SKILL_READ,
        PermissionKey.SKILL_MANAGE,
        PermissionKey.ACTIVITY_READ,
        PermissionKey.COST_READ,
        PermissionKey.MEMORY_ACCESS_MANAGE,
        # Organization-scoped only: an Agent's own Owner cannot set its limit, since
        # dividing the allowance is the Organization's decision.
        PermissionKey.LLM_BUDGET_MANAGE,
        # Organization-scoped only, like the spend limit: a bigger size spends the
        # Organization's shared capacity, so Agent Owners and Editors cannot pick one.
        PermissionKey.AGENT_SIZE_MANAGE,
        # Organization-scoped only, like the size: a browser needs a bigger size and
        # downloads several hundred MB onto the Agent's volume.
        PermissionKey.AGENT_BROWSER_MANAGE,
        # Organization-scoped only: which tools a listen-in turn may use decides what anyone
        # in a listen-in channel can make the Agent do without mentioning it.
        PermissionKey.AGENT_LISTEN_IN_MANAGE,
        # Buying credit spends the Owner's money, so it stays with the Owner.
        PermissionKey.BILLING_MANAGE,
        # Changing or archiving any workflow of the Organization; a workflow's creator
        # may always change their own.
        PermissionKey.WORKFLOW_MANAGE,
        # Which Agents stay on hold when the Tier no longer covers them all is the
        # Organization's decision, like dividing its spend.
        PermissionKey.TIER_HOLD_MANAGE,
        # Organization-scoped only: watching what Agents do and deciding what counts as
        # unusual is oversight of the Organization, so an Agent's own Owner who is a
        # Member neither sees an Agent's Anomalies nor changes its normal.
        PermissionKey.ANOMALY_READ,
        PermissionKey.ANOMALY_MANAGE,
        # Organization-scoped only: an Organization MCP Server lends one Organization
        # credential to many Agents, so choosing it is not an Agent Owner's call.
        PermissionKey.MCP_SERVER_MANAGE,
        # Organization-scoped only: Shared Transcripts belong to the Organization, so its
        # Owners and Admins list, rename and revoke any of them, whoever shared them.
        PermissionKey.SHARED_TRANSCRIPT_MANAGE,
        PermissionKey.EGRESS_READ,
        PermissionKey.EGRESS_MANAGE,
    }
)
_ADMIN_ORGANIZATION_KEYS = _OWNER_ORGANIZATION_KEYS - {
    PermissionKey.ORGANIZATION_DELETE,
    PermissionKey.ORGANIZATION_OWNERSHIP_TRANSFER,
    PermissionKey.BILLING_MANAGE,
}
_MEMBER_ORGANIZATION_KEYS = frozenset(
    {
        PermissionKey.ORGANIZATION_READ,
        PermissionKey.AGENT_CREATE,
        PermissionKey.TEMPLATE_READ,
        PermissionKey.SKILL_READ,
    }
)
_ORGANIZATION_ROLE_GRANTS: Mapping[OrganizationRole, frozenset[PermissionKey]] = MappingProxyType(
    {
        OrganizationRole.OWNER: _OWNER_ORGANIZATION_KEYS,
        OrganizationRole.ADMIN: _ADMIN_ORGANIZATION_KEYS,
        OrganizationRole.MEMBER: _MEMBER_ORGANIZATION_KEYS,
    }
)

ORG_OWNER_ONLY_ROLES: frozenset[OrganizationRole] = frozenset({OrganizationRole.OWNER})
IMPLICIT_AGENT_OWNER_ROLES: frozenset[OrganizationRole] = frozenset({OrganizationRole.OWNER, OrganizationRole.ADMIN})

_VIEWER_KEYS = frozenset(
    {
        PermissionKey.AGENT_READ,
        PermissionKey.ACTIVITY_READ,
        PermissionKey.COST_READ,
        PermissionKey.TASK_READ,
    }
)
_EDITOR_KEYS = _VIEWER_KEYS | {
    PermissionKey.AGENT_UPDATE,
    PermissionKey.AGENT_LIFECYCLE_MANAGE,
    PermissionKey.AGENT_SECRET_MANAGE,
}
# Memory is Owner-only: enabling it starts paid Hindsight model calls for the Agent.
# Sharing a Conversation publishes other people's messages, so it is Owner-only too.
_OWNER_KEYS = _EDITOR_KEYS | {
    PermissionKey.AGENT_DELETE,
    PermissionKey.AGENT_ACCESS_MANAGE,
    PermissionKey.AGENT_MEMORY_MANAGE,
    PermissionKey.AGENT_CONVERSATION_SHARE,
}
SYSTEM_AGENT_ACCESS_ROLE_GRANTS: dict[UUID, frozenset[PermissionKey]] = {
    AGENT_VIEWER_ROLE_ID: _VIEWER_KEYS,
    AGENT_EDITOR_ROLE_ID: _EDITOR_KEYS,
    AGENT_OWNER_ROLE_ID: _OWNER_KEYS,
}


def organization_role_allows(role: OrganizationRole, permission: PermissionKey) -> bool:
    return permission in _ORGANIZATION_ROLE_GRANTS.get(role, frozenset())
