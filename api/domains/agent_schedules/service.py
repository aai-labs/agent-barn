"""An Agent's native schedules, which live only in its runtime's own job store.

A running Agent's are read through its trigger server (each Bot has its own) and kept as a
snapshot: a read within SNAPSHOT_TTL reuses it, and a stopped or unreachable Agent shows it as
stale. A Parent Agent's list includes its Bots'. Pause, resume and remove go to the pod, which
also records a removed job's name so the Agent's startup checklist leaves it out.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton
from pydantic import ValidationError

from api.core.config import Config
from api.domains.activity.models import BackgroundWake
from api.domains.activity.service import ActivityService
from api.domains.agent_schedules.models import (
    NOISY_MIN_RUNS,
    NOISY_SILENT_SHARE,
    NOISY_WINDOW,
    RUN_WAKE_MARGIN,
    SNAPSHOT_TTL,
    AgentScheduleRead,
    AgentScheduleSourceRead,
    AgentSchedulesRead,
    AgentSkillsRead,
    AgentToolsRead,
    PodSchedule,
    PodSchedules,
    ScheduleAction,
    ScheduleEdit,
)
from api.domains.agent_schedules.repository import AgentScheduleRepository
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent, AgentStatus, trigger_target
from api.domains.agents.service import AgentService
from api.domains.auth.models import CurrentUserContext
from api.domains.platform_admin.models import StatsGranularity, StatsWindow
from api.domains.rbac.catalog import PermissionKey
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.kubernetes.client import KubernetesClient

logger = logging.getLogger(__name__)

SCHEDULES_PATH = "/agent-triggers/v1/schedules"
SKILLS_PATH = "/agent-triggers/v1/skills"
TOOLS_PATH = "/agent-triggers/v1/tools"
_UNREACHABLE = "The Agent couldn't be reached. Try again in a moment."
_NEEDS_APPROVALS_OFF = "This schedule runs a command without a check. Turn command approval off to resume it."
_RESTART_FOR_CHOICES = "Restart the agent to choose skills or tools for its schedules."
_CHOICES_CHANGED = "This agent's skills or tools have changed. Cancel and edit the schedule again."


class _PodUnavailable(Exception):
    pass


@dataclass(frozen=True)
class _Source:
    agent: Agent
    schedules: list[PodSchedule]
    captured_at: datetime | None
    stale: bool


@inject
@singleton
@dataclass
class AgentScheduleService:
    repository: AgentScheduleRepository
    authorization: AgentAuthorization
    agents: AgentService
    activity: ActivityService
    k8s: KubernetesClient
    config: Config

    def list_schedules(self, agent_id: UUID, context: CurrentUserContext) -> AgentSchedulesRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        owners = [agent]
        if agent.parent_agent_id is None:
            bots = self.agents.live_bots(agent)
            readable = self.authorization.allowed_actions(context, bots)
            owners += [bot for bot in bots if PermissionKey.ACTIVITY_READ in readable.get(bot.id, [])]
        allowed = self.authorization.allowed_actions(context, owners)
        snapshots = self.repository.find_snapshots(agent.organization_id, [owner.id for owner in owners])
        now = datetime.now(UTC)
        sources = []
        for owner in owners:
            snapshot = snapshots.get(owner.id)
            saved = _parse(snapshot.schedules) if snapshot else None
            captured_at = snapshot.captured_at if snapshot else None
            running = owner.status == AgentStatus.RUNNING
            if running and saved is not None and captured_at and now - captured_at < SNAPSHOT_TTL:
                sources.append(_Source(owner, saved, captured_at, stale=False))
                continue
            if running:
                try:
                    sources.append(_Source(owner, self._refresh(owner, now), now, stale=False))
                    continue
                except _PodUnavailable:
                    if saved is None and owner.id == agent.id:
                        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNREACHABLE) from None
            sources.append(_Source(owner, saved or [], captured_at, stale=True))

        window = StatsWindow(start=now - NOISY_WINDOW, end=now, period=None, granularity=StatsGranularity.HOUR)
        schedules = []
        for source in sources:
            actions = allowed.get(source.agent.id, [])
            wakes = (
                self.activity.background_wakes(source.agent, window)
                if any(schedule.runs for schedule in source.schedules)
                else []
            )
            schedules += _reads(source, wakes, window, actions)
        return AgentSchedulesRead(
            schedules=schedules,
            sources=[
                AgentScheduleSourceRead(
                    agent_id=source.agent.id,
                    agent_name=source.agent.name,
                    captured_at=source.captured_at,
                    stale=source.stale,
                )
                for source in sources
            ],
        )

    def change(self, agent_id: UUID, schedule_id: str, action: ScheduleAction, context: CurrentUserContext) -> None:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        if agent.status != AgentStatus.RUNNING:
            raise HTTPException(status.HTTP_409_CONFLICT, "Start the Agent to change its schedules.")
        if action == ScheduleAction.REMOVE:
            code, _ = self._call(agent, "DELETE", f"{SCHEDULES_PATH}/{schedule_id}")
        else:
            code, _ = self._call(agent, "POST", f"{SCHEDULES_PATH}/{schedule_id}/{action.value}")
        if code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "This schedule no longer exists.")
        if code == status.HTTP_423_LOCKED:
            raise HTTPException(status.HTTP_409_CONFLICT, _NEEDS_APPROVALS_OFF)
        if code == status.HTTP_409_CONFLICT:
            raise HTTPException(status.HTTP_409_CONFLICT, "This schedule can't be changed from here.")
        if code != status.HTTP_204_NO_CONTENT:
            logger.warning("Agent %s answered HTTP %s to a schedule %s", agent.id, code, action.value)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNREACHABLE)
        # The person sees their own change at once rather than a list from before it.
        try:
            self._refresh(agent, datetime.now(UTC))
        except _PodUnavailable:
            logger.warning("Agent %s changed a schedule but could not be read again", agent.id)

    def edit(self, agent_id: UUID, schedule_id: str, edit: ScheduleEdit, context: CurrentUserContext) -> None:
        """Change a job's schedule, prompt, skills or tools in the Agent's runtime."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        if agent.status != AgentStatus.RUNNING:
            raise HTTPException(status.HTTP_409_CONFLICT, "Start the Agent to change its schedules.")
        code, _ = self._call(
            agent, "PATCH", f"{SCHEDULES_PATH}/{schedule_id}", edit.model_dump_json(exclude_none=True).encode()
        )
        if code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "This schedule no longer exists.")
        if code == status.HTTP_409_CONFLICT:
            raise HTTPException(status.HTTP_409_CONFLICT, "This schedule can't be changed from here.")
        if code == status.HTTP_400_BAD_REQUEST:
            # The trigger server's own check: a skill or tool the Agent no longer has, which the
            # form offered from an earlier read.
            raise HTTPException(status.HTTP_400_BAD_REQUEST, _CHOICES_CHANGED)
        if code == status.HTTP_422_UNPROCESSABLE_CONTENT:
            # The runtime refused the values themselves, such as instructions it will not run.
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The agent refused this change. Try different wording.")
        if code != status.HTTP_204_NO_CONTENT:
            logger.warning("Agent %s answered HTTP %s to a schedule edit", agent.id, code)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNREACHABLE)
        try:
            self._refresh(agent, datetime.now(UTC))
        except _PodUnavailable:
            logger.warning("Agent %s edited a schedule but could not be read again", agent.id)

    def installed_skills(self, agent_id: UUID, context: CurrentUserContext) -> AgentSkillsRead:
        """The skills one of the Agent's jobs can attach; none on a runtime without per-job skills."""
        return self._choices(agent_id, context, SKILLS_PATH, AgentSkillsRead)

    def installed_tools(self, agent_id: UUID, context: CurrentUserContext) -> AgentToolsRead:
        """The tools one of the Agent's jobs can be limited to; none on a runtime without per-job tools."""
        return self._choices(agent_id, context, TOOLS_PATH, AgentToolsRead)

    def _choices[Read: AgentSkillsRead | AgentToolsRead](
        self, agent_id: UUID, context: CurrentUserContext, path: str, read: type[Read]
    ) -> Read:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        if agent.status != AgentStatus.RUNNING:
            raise HTTPException(status.HTTP_409_CONFLICT, "Start the Agent to change its schedules.")
        code, body = self._call(agent, "GET", path)
        if code == status.HTTP_404_NOT_FOUND:
            # A trigger server from before these lists; the Agent gets the new one when it restarts.
            raise HTTPException(status.HTTP_409_CONFLICT, _RESTART_FOR_CHOICES)
        if code != status.HTTP_200_OK:
            logger.warning("Agent %s answered HTTP %s for %s", agent.id, code, path)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNREACHABLE)
        try:
            return read.model_validate_json(body)
        except ValidationError:
            logger.warning("Agent %s answered %s with what could not be read", agent.id, path)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNREACHABLE) from None

    def _refresh(self, agent: Agent, now: datetime) -> list[PodSchedule]:
        try:
            code, body = self._call(agent, "GET", SCHEDULES_PATH)
        except HTTPException:
            raise _PodUnavailable from None
        if code != status.HTTP_200_OK:
            logger.warning("Agent %s answered HTTP %s for its schedules", agent.id, code)
            raise _PodUnavailable
        try:
            schedules = PodSchedules.model_validate_json(body).schedules
        except ValidationError:
            logger.warning("Agent %s answered with schedules that could not be read", agent.id)
            raise _PodUnavailable from None
        self.repository.save_snapshot(
            agent.id, agent.organization_id, [schedule.model_dump(mode="json") for schedule in schedules], now
        )
        return schedules

    def _call(self, agent: Agent, method: str, path: str, body: bytes = b"") -> tuple[int, bytes]:
        if not agent.communication_key_encrypted:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNREACHABLE)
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
            logger.warning("Agent %s could not be reached for its schedules", agent.id)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNREACHABLE) from None
        return code, response


def _parse(stored: list) -> list[PodSchedule] | None:
    try:
        return PodSchedules.model_validate({"schedules": stored}).schedules
    except ValidationError:
        return None


def _reads(
    source: _Source, wakes: list[BackgroundWake], window: StatsWindow, actions: list[PermissionKey]
) -> list[AgentScheduleRead]:
    can_manage = source.agent.status == AgentStatus.RUNNING and PermissionKey.AGENT_UPDATE in actions
    show_spend = PermissionKey.COST_READ in actions
    unmatched = list(wakes)
    reads = []
    for schedule in source.schedules:
        recent = [run for run in schedule.runs if window.start <= run.at < window.end]
        matched: list[BackgroundWake] = []
        for run in recent:
            wake = next(
                (
                    item
                    for item in unmatched
                    if item.started_at <= run.at + RUN_WAKE_MARGIN and item.ended_at >= run.at - RUN_WAKE_MARGIN
                ),
                None,
            )
            if wake is not None:
                unmatched.remove(wake)
                matched.append(wake)
        failed = sum(1 for run in recent if run.failed)
        silent = sum(1 for run in recent if not run.useful and not run.failed)
        # Noisy is about what finished runs said, so failures are left out of it.
        finished = len(recent) - failed
        reads.append(
            AgentScheduleRead(
                **schedule.model_dump(exclude={"runs"}),
                agent_id=source.agent.id,
                agent_name=source.agent.name,
                recent_runs=len(recent),
                failed_runs=failed,
                silent_runs=silent,
                background_wakes=len(matched),
                background_spend=round(sum(wake.spend for wake in matched), 6) if show_spend else None,
                noisy=finished >= NOISY_MIN_RUNS and silent >= NOISY_SILENT_SHARE * finished,
                can_manage=can_manage and not schedule.managed,
            )
        )
    return reads
