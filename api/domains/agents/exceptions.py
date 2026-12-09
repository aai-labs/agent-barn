from fastapi import status
from fastapi.exceptions import HTTPException

from api.domains.agents.models import Agent, storage_move_in_flight, storage_move_unfinished
from api.domains.restore_points.models import ContentMeasurement
from api.domains.usage.models import SuspensionReason


class AgentProvisioningPrecondition(HTTPException):
    """Raised when a start request fails a check, such as an Agent already running.

    The Agent keeps its current status and its recorded error. Any other exception
    raised while provisioning moves the Agent to ERROR and records why it failed.
    """


class ModelUnavailable(AgentProvisioningPrecondition):
    """The model the Agent would run is one its Organization can't use."""


def refuse_on_bot(agent: Agent) -> None:
    if agent.parent_agent_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This Bot runs inside Parent Agent {agent.parent_agent_id}. Do this on the Parent Agent.",
        )


STORAGE_MOVING_DETAIL = "This agent's storage is being moved. Wait for it to finish."
STORAGE_MOVE_INTERRUPTED_DETAIL = "Moving this agent's storage was interrupted. Finish moving it first."
STORAGE_MOVE_REQUIRED = "STORAGE_MOVE_REQUIRED"


def refuse_during_storage_move(agent: Agent) -> None:
    """Refuse anything that would use the Agent or its volume before a move has its files back.

    A move that was interrupted refuses too: its files may exist only in its backup."""
    if storage_move_in_flight(agent):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=STORAGE_MOVING_DETAIL)
    if storage_move_unfinished(agent):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=STORAGE_MOVE_INTERRUPTED_DETAIL)


class StorageMoveRequired(HTTPException):
    """A storage size smaller than the Agent's volume needs its files moved, stopping it while they
    move, which is only done when asked for. Carries what a confirmation shows: what the volume
    asks for now, what the files last took and when (None if never measured), and the most they
    may take for the move to go ahead."""

    def __init__(
        self,
        provisioned_storage_bytes: int,
        measurement: ContentMeasurement | None,
        fit_limit_bytes: int,
    ) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": STORAGE_MOVE_REQUIRED,
                "message": (
                    "A smaller size moves this agent's files to new storage. The agent is stopped while they move."
                ),
                "provisioned_storage_bytes": provisioned_storage_bytes,
                "content_bytes": measurement.content_bytes if measurement else None,
                "content_measured_at": (
                    measurement.measured_at.isoformat() if measurement and measurement.measured_at else None
                ),
                "fit_limit_bytes": fit_limit_bytes,
            },
        )


class AgentLimitReached(HTTPException):
    """An Organization already runs as many Agents as it may."""

    def __init__(self, limit: int) -> None:
        agents = "one agent" if limit == 1 else f"{limit} agents"
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=f"This organization can have {agents}.")


_SUSPENDED = "This agent is suspended and can't start."
_SUSPENSION_MESSAGES = {
    SuspensionReason.TIER: "This agent is on hold because your organization's tier doesn't cover it. "
    "An owner or admin can release it when there's room.",
}


class AgentSuspended(HTTPException):
    """A suspended Agent can't start until it is resumed."""

    def __init__(self, reason: SuspensionReason | None) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "AGENT_SUSPENDED",
                "reason": reason.value if reason is not None else None,
                "message": _SUSPENSION_MESSAGES[reason] if reason is not None else _SUSPENDED,
            },
        )


class BotTokenConflictHTTPException(HTTPException):
    def __init__(self, agent_name: str, platform: str = "Slack"):
        self.status_code = status.HTTP_409_CONFLICT
        self.detail = (
            f"This {platform} bot token is already in use by agent '{agent_name}'. "
            f"Each agent must use a distinct {platform} app."
        )


class AgentQuarantined(HTTPException):
    """An Agent stopped for critical unusual activity can't start until it is released."""

    def __init__(self) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "AGENT_QUARANTINED",
                "message": "This agent was stopped because of critical unusual activity. "
                "An owner or admin can release it once the activity is resolved.",
            },
        )
