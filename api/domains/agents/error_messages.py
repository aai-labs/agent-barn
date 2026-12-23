import enum

from api.domains.agents.provisioning_errors import (
    AgentProvisioningOperation,
    normalize_agent_provisioning_error,
)


class AgentCrashReason(str, enum.Enum):
    EXITED = "exited"
    OUT_OF_MEMORY = "out_of_memory"
    CANNOT_START = "cannot_start"
    IMAGE_UNAVAILABLE = "image_unavailable"
    NOT_READY = "not_ready"
    BOT_NOT_RUNNING = "bot_not_running"


_RESTARTS = "It restarts by itself, so it may already be running again. A message it was answering may be lost."
_DOWN = "Until it runs, it won't answer messages or run its schedules."
BOT_STARTUP_MESSAGE = (
    "This Bot couldn't start. Try restarting its Parent Agent. "
    "If the error comes back, contact support with the Bot and Parent Agent names."
)

CRASH_HEADLINES: dict[AgentCrashReason, str] = {
    AgentCrashReason.EXITED: "{name} crashed",
    AgentCrashReason.OUT_OF_MEMORY: "{name} ran out of memory",
    AgentCrashReason.CANNOT_START: "{name} can't start",
    AgentCrashReason.IMAGE_UNAVAILABLE: "{name} can't start",
    AgentCrashReason.NOT_READY: "{name} isn't becoming ready",
    AgentCrashReason.BOT_NOT_RUNNING: "{name} isn't running",
}

CRASH_MESSAGES: dict[AgentCrashReason, str] = {
    AgentCrashReason.EXITED: f"The agent stopped unexpectedly. {_RESTARTS}",
    AgentCrashReason.OUT_OF_MEMORY: f"The agent used all of its memory and was stopped. {_RESTARTS}",
    AgentCrashReason.CANNOT_START: f"Part of its setup is missing or wrong. Ask an administrator to check it. {_DOWN}",
    AgentCrashReason.IMAGE_UNAVAILABLE: (
        f"Its software could not be downloaded. Ask an administrator to check it. {_DOWN}"
    ),
    AgentCrashReason.NOT_READY: f"It has not been ready for at least 10 minutes. Try restarting it. {_DOWN}",
    AgentCrashReason.BOT_NOT_RUNNING: f"{BOT_STARTUP_MESSAGE} {_DOWN}",
}

_POD_REASON_MESSAGES: dict[str, str] = {
    "CrashLoopBackOff": "Agent is crashing repeatedly on startup. Check the agent logs for details.",
    "OOMKilledCrashLoop": "Agent keeps crashing because it runs out of memory.",
    "OOMKilled": "Agent was killed — it ran out of memory.",
    "ImagePullBackOff": "Failed to pull the agent image. Check that the image registry is accessible and pull credentials are configured.",
    "ErrImagePull": "Failed to pull the agent image. Check that the image exists and the registry is reachable.",
    "CreateContainerConfigError": "Container configuration error — a secret or environment variable may be missing.",
    "CreateContainerError": "Failed to create the container. Check the pod configuration.",
    "Error": "Agent exited with an error.",
    "Completed": "Agent process exited unexpectedly.",
}


def friendly_pod_reason(raw: str | None) -> str | None:
    if raw is None:
        return None
    if raw.startswith("exit code "):
        return "Agent exited unexpectedly."
    return _POD_REASON_MESSAGES.get(raw, "Agent stopped for an unexpected reason.")


def friendly_k8s_error(
    exc: Exception,
    *,
    operation: AgentProvisioningOperation = AgentProvisioningOperation.START,
) -> str:
    """One-line sanitized, parsed rendering of a provisioning failure."""
    return normalize_agent_provisioning_error(exc, operation=operation).display_message
