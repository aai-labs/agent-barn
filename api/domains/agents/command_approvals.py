"""Always-allowed commands: the patterns someone answered "Always" for on a Hermes Agent.

Hermes keeps them only on the Agent's volume (its `command_allowlist`), so they are read and
revoked through the Agent's own trigger server, and only while it runs. Hermes holds the list in
memory once loaded and drops a removed pattern only when it restarts, so a revoke restarts the
Agent. OpenClaw runs every command without asking and has no such list.
"""

import json
import logging
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton
from pydantic import BaseModel, Field

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent, AgentStatus, AgentType, trigger_target
from api.domains.agents.service import AgentService
from api.domains.auth.models import CurrentUserContext
from api.domains.events.dispatch import resolve_actor_identity
from api.domains.rbac.catalog import PermissionKey
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.kubernetes.client import KubernetesClient

logger = logging.getLogger(__name__)

COMMAND_APPROVALS_PATH = "/agent-triggers/v1/command-approvals"
COMMAND_APPROVALS_REVOKE_PATH = f"{COMMAND_APPROVALS_PATH}/revoke"
# Hermes stores one approval key per pattern; a longer one is not one of its patterns.
MAX_PATTERN_LENGTH = 2_000


class AgentCommandApprovalsRead(BaseModel):
    patterns: list[str]


class AgentCommandApprovalRevoke(BaseModel):
    pattern: str = Field(min_length=1, max_length=MAX_PATTERN_LENGTH)


@inject
@singleton
@dataclass
class AgentCommandApprovalService:
    agents: AgentService
    authorization: AgentAuthorization
    k8s: KubernetesClient
    config: Config

    def list(self, agent_id: UUID, context: CurrentUserContext) -> AgentCommandApprovalsRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_READ)
        code, body = self._call(agent, "GET", COMMAND_APPROVALS_PATH, b"")
        if code != status.HTTP_200_OK:
            raise _unavailable(agent, code)
        try:
            patterns = json.loads(body)["patterns"]
        except KeyError, TypeError, ValueError:
            raise _unavailable(agent, code) from None
        held = [pattern for pattern in patterns if isinstance(pattern, str)] if isinstance(patterns, list) else None
        if held is None or len(held) != len(patterns):
            raise _unavailable(agent, code)
        return AgentCommandApprovalsRead(patterns=sorted(set(held)))

    def revoke(self, agent_id: UUID, pattern: str, context: CurrentUserContext) -> None:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_LIFECYCLE_MANAGE)
        _require_grants(agent)

        def remove(current: Agent) -> None:
            code, _ = self._call(
                current, "POST", COMMAND_APPROVALS_REVOKE_PATH, json.dumps({"pattern": pattern}).encode()
            )
            if code == status.HTTP_404_NOT_FOUND:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "This command is not always allowed.")
            if code != status.HTTP_204_NO_CONTENT:
                raise _unavailable(current, code)

        # Until it restarts, Hermes still holds the pattern in memory and would write it back,
        # so the pattern is removed only when the restart is sure to follow.
        self.agents.change_then_restart(agent.id, resolve_actor_identity(context, agent.organization_id), remove)

    def _call(self, agent: Agent, method: str, path: str, body: bytes) -> tuple[int, bytes]:
        _require_grants(agent)
        if not agent.communication_key_encrypted:
            raise HTTPException(status.HTTP_409_CONFLICT, "Start the Agent to see its always-allowed commands.")
        key = decrypt_token(agent.communication_key_encrypted, self.config.agent_token_encryption_key)
        pod_id, port = trigger_target(agent)
        try:
            code, response, _ = self.k8s.proxy_to_agent(
                f"agent-{pod_id}",
                self.config.k8s_namespace,
                port,
                path,
                method,
                body,
                {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
        except Exception:
            logger.warning("Agent %s could not be reached for its always-allowed commands", agent.id)
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "The Agent couldn't be reached. Try again in a moment."
            ) from None
        return code, response


def _require_grants(agent: Agent) -> None:
    if agent.agent_type != AgentType.HERMES:
        raise HTTPException(status.HTTP_409_CONFLICT, "This Agent runs commands without asking for approval.")
    if agent.parent_agent_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "A Bot's always-allowed commands are its Parent Agent's.")
    if agent.status != AgentStatus.RUNNING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Start the Agent to see its always-allowed commands.")


def _unavailable(agent: Agent, code: int) -> HTTPException:
    logger.warning("Agent %s answered HTTP %s for its always-allowed commands", agent.id, code)
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The Agent couldn't be reached. Try again in a moment.")
