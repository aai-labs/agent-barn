import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from injector import inject, singleton

from api.core.config import Config
from api.core.utils import create_injector
from api.domains.agents.error_messages import AgentCrashReason
from api.domains.agents.models import (
    Agent,
    AgentStatus,
    managed_update_in_flight,
    pod_agent_id,
    storage_move_unfinished,
)
from api.domains.agents.repository import AgentRepository
from api.domains.communications.delivery_repository import CommunicationDeliveryRepository
from api.domains.communications.gateway_service import CommunicationsGatewayService
from api.domains.events import EventDeliveryDispatcher
from api.domains.restore_points.service import RestorePointService
from api.infrastructure.kubernetes.client import CRASH_LOOP, OUT_OF_MEMORY, KubernetesClient, PodHealth

logger = logging.getLogger(__name__)

CHAT_RESTART_EXIT_CODE = 75
IMAGE_PULL_GRACE = timedelta(minutes=3)
NOT_READY_GRACE = timedelta(minutes=10)
RECOVERED_AFTER = timedelta(minutes=10)
WEB_CHAT_GRACE = timedelta(minutes=3)
HEALTHZ_DEADLINE_SECONDS = 20
HEALTHZ_WORKERS = 10
_IMAGE_REASONS = frozenset({"ImagePullBackOff", "ErrImagePull"})
_CONFIG_REASONS = frozenset({"CreateContainerConfigError", "CreateContainerError"})


class HealthCheckPassError(RuntimeError):
    pass


@dataclass(frozen=True)
class HealthFinding:
    values: dict[str, datetime | None]
    crash: AgentCrashReason | None = None


def judge_pod(agent: Agent, pod: PodHealth, now: datetime) -> HealthFinding:
    crash_exit = pod.exited_at is not None and pod.exit_code != CHAT_RESTART_EXIT_CODE
    unready_since = None if pod.ready else agent.unready_since or now
    reason = _crash_reason(agent, pod, crash_exit, unready_since, now)
    recent_exit = crash_exit and pod.exited_at is not None and now - pod.exited_at < RECOVERED_AFTER
    state: dict[str, datetime | None] = {
        "exits_seen_until": max(agent.exits_seen_until, pod.exited_at or agent.exits_seen_until),
        "unready_since": unready_since,
        "crashed_since": _episode(agent, reason, recovered=pod.ready and not recent_exit, now=now),
    }
    return _finding(agent, state, reason)


def judge_bot(bot: Agent, *, served: bool, now: datetime) -> HealthFinding:
    reason = None if served else AgentCrashReason.BOT_NOT_RUNNING
    return _finding(bot, {"crashed_since": _episode(bot, reason, recovered=served, now=now)}, reason)


def _finding(agent: Agent, state: dict[str, datetime | None], reason: AgentCrashReason | None) -> HealthFinding:
    return HealthFinding(
        values={name: value for name, value in state.items() if getattr(agent, name) != value},
        crash=reason if agent.crashed_since is None else None,
    )


def _episode(agent: Agent, reason: AgentCrashReason | None, *, recovered: bool, now: datetime) -> datetime | None:
    if reason is not None:
        return agent.crashed_since or now
    return None if recovered else agent.crashed_since


def _crash_reason(
    agent: Agent, pod: PodHealth, crash_exit: bool, unready_since: datetime | None, now: datetime
) -> AgentCrashReason | None:
    new_exit = crash_exit and pod.exited_at is not None and pod.exited_at > agent.exits_seen_until
    looping = pod.waiting_reason == CRASH_LOOP and pod.exit_code != CHAT_RESTART_EXIT_CODE
    if new_exit or looping:
        return AgentCrashReason.OUT_OF_MEMORY if pod.exit_reason == OUT_OF_MEMORY else AgentCrashReason.EXITED
    if pod.waiting_reason in _CONFIG_REASONS:
        return AgentCrashReason.CANNOT_START
    if unready_since is None:
        return None
    if pod.waiting_reason in _IMAGE_REASONS:
        return AgentCrashReason.IMAGE_UNAVAILABLE if now - unready_since >= IMAGE_PULL_GRACE else None
    return AgentCrashReason.NOT_READY if now - unready_since >= NOT_READY_GRACE else None


def cannot_reply(agent: Agent, parent: Agent, pod: PodHealth | None, served: set[str] | None, now: datetime) -> bool:
    stopped = [row for row in (agent, parent) if row.status != AgentStatus.RUNNING]
    if stopped:
        return any(now - row.updated_at >= WEB_CHAT_GRACE for row in stopped)
    if pod is None:
        return False
    if pod.ready:
        missing = agent.id != parent.id and served is not None and str(agent.id) not in served
        return missing and agent.crashed_since is not None and now - agent.crashed_since >= WEB_CHAT_GRACE
    grace = NOT_READY_GRACE if parent.crashed_since is None else WEB_CHAT_GRACE
    return parent.unready_since is not None and now - parent.unready_since >= grace


def _checkable(agent: Agent) -> bool:
    return agent.deleted_at is None and agent.status == AgentStatus.RUNNING and not _being_changed(agent)


def _being_changed(agent: Agent) -> bool:
    return managed_update_in_flight(agent) or storage_move_unfinished(agent)


def _pod_name(agent: Agent) -> str:
    return f"agent-{pod_agent_id(agent)}"


@inject
@singleton
@dataclass
class AgentHealthCheckService:
    repository: AgentRepository
    k8s: KubernetesClient
    restore_points: RestorePointService
    event_delivery_dispatcher: EventDeliveryDispatcher
    deliveries: CommunicationDeliveryRepository
    communications: CommunicationsGatewayService
    config: Config

    def check(self) -> None:
        agents = self.repository.list_health_check_targets()
        parents = {agent.id: agent for agent in agents if agent.parent_agent_id is None and _checkable(agent)}
        bots = [agent for agent in agents if agent.parent_agent_id in parents]
        pods = self._pods([_pod_name(parent) for parent in parents.values()])
        served = self._served_bots({_pod_name(bot) for bot in bots if pods[_pod_name(bot)].ready})
        failed = 0
        for agent in [*parents.values(), *bots]:
            try:
                self._check(agent, pods[_pod_name(agent)], served.get(_pod_name(agent)))
            except Exception:
                logger.exception("Could not check the health of agent %s", agent.id)
                failed += 1
        accepted_before = datetime.now(UTC) - WEB_CHAT_GRACE
        for agent_id in self.deliveries.agents_with_waiting_web_chat(accepted_before=accepted_before):
            try:
                self._end_web_chat_if_down(agent_id, pods, served, accepted_before)
            except Exception:
                logger.exception("Could not end the waiting Web Chat messages of agent %s", agent_id)
                failed += 1
        if failed:
            raise HealthCheckPassError(f"{failed} Agent(s) could not be checked")

    def _end_web_chat_if_down(
        self, agent_id: UUID, pods: dict[str, PodHealth], served: dict[str, set[str]], accepted_before: datetime
    ) -> None:
        if not self._is_down(agent_id, lambda name: (pods.get(name), served.get(name))):
            return
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if acquired and self._is_down(agent_id, self._look):
                self.communications.end_waiting_web_chat(agent_id, accepted_before=accepted_before)

    def _is_down(self, agent_id: UUID, look: Callable[[str], tuple[PodHealth | None, set[str] | None]]) -> bool:
        agent = self.repository.get_by_id(agent_id)
        parent = self.repository.get_by_id(pod_agent_id(agent)) if agent is not None else None
        if agent is None or parent is None or _being_changed(agent) or _being_changed(parent):
            return False
        pod, served = look(_pod_name(agent))
        if not cannot_reply(agent, parent, pod, served, datetime.now(UTC)):
            return False
        return not self.restore_points.has_blocking_operation(parent.id)

    def _look(self, name: str) -> tuple[PodHealth, set[str] | None]:
        pod = self._pods([name])[name]
        return pod, self._served_bots({name}).get(name) if pod.ready else None

    def _check(self, agent: Agent, pod: PodHealth, served: set[str] | None) -> None:
        finding = self._judge(agent, pod, lambda: served)
        if not finding.values and finding.crash is None:
            return
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                return
            current = self.repository.get_by_id(agent.id)
            parent = self.repository.get_by_id(pod_agent_id(agent))
            if current is None or parent is None or not _checkable(current) or not _checkable(parent):
                return
            if self.restore_points.has_blocking_operation(parent.id):
                return
            name = _pod_name(current)
            finding = self._judge(current, self._pods([name])[name], lambda: self._served_bots({name}).get(name))
            if not finding.values and finding.crash is None:
                return
            delivery_ids = self.repository.record_health_state(
                current.id, finding.values, crash_reason=finding.crash.value if finding.crash else None
            )
        self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)

    @staticmethod
    def _judge(agent: Agent, pod: PodHealth, served: Callable[[], set[str] | None]) -> HealthFinding:
        now = datetime.now(UTC)
        if agent.parent_agent_id is None:
            return judge_pod(agent, pod, now)
        bots = served() if pod.ready else None
        return HealthFinding({}) if bots is None else judge_bot(agent, served=str(agent.id) in bots, now=now)

    def _pods(self, names: list[str]) -> dict[str, PodHealth]:
        return self.k8s.get_pods_health(names, self.config.k8s_namespace) if names else {}

    def _served_bots(self, pod_names: set[str]) -> dict[str, set[str]]:
        if not pod_names:
            return {}
        executor = ThreadPoolExecutor(max_workers=HEALTHZ_WORKERS)
        futures = {name: executor.submit(self._fetch_served_bots, name) for name in pod_names}
        wait(futures.values(), timeout=HEALTHZ_DEADLINE_SECONDS)
        executor.shutdown(wait=False, cancel_futures=True)
        results = {
            name: future.result() for name, future in futures.items() if future.done() and not future.cancelled()
        }
        return {name: bots for name, bots in results.items() if bots is not None}

    def _fetch_served_bots(self, pod_name: str) -> set[str] | None:
        try:
            served = self.k8s.fetch_agent_healthz(pod_name, self.config.k8s_namespace).get("served_bots")
            return None if served is None else {str(UUID(str(bot_id))) for bot_id in served}
        except Exception:
            logger.warning("Could not ask %s which Bots it serves", pod_name, exc_info=True)
            return None


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    create_injector().get(AgentHealthCheckService).check()
