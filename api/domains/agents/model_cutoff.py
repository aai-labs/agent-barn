import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from injector import inject, singleton

from api.domains.agent_settings.lookup import AgentSettingsLookupService
from api.domains.agents.models import Agent, AgentStatus, managed_update_in_flight, storage_move_unfinished
from api.domains.agents.provisioning_errors import model_unavailable_failure
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService, record_stop
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.llm_providers.access import ModelNotStored, ProviderNotOpen, UnknownConnection
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.restore_points.service import RestorePointService

logger = logging.getLogger(__name__)

SWEEP_ACTOR = ActorIdentity(type=ActorIdentityType.SYSTEM, id="llm-provider-access")


@dataclass
class _CutOff:
    """Whether an Agent's Organization can no longer use the model it runs or the one it would start
    on, its own or its default, each answer read once per call."""

    access: LlmProviderAccessLookup
    settings: AgentSettingsLookupService
    refused: dict[tuple[str, UUID], bool] = field(default_factory=dict)
    defaults: dict[UUID, str] = field(default_factory=dict)

    def __call__(self, organization_id: UUID, model: str, running_model: str) -> bool:
        if running_model and self._refused(running_model, organization_id):
            return True
        if not model and organization_id not in self.defaults:
            self.defaults[organization_id] = self.settings.resolve_default_model(organization_id)
        return self._refused(model or self.defaults[organization_id], organization_id)

    def _refused(self, model: str, organization_id: UUID) -> bool:
        key = (model, organization_id)
        if key not in self.refused:
            try:
                self.access.check_models([model], organization_id)
                self.refused[key] = False
            except UnknownConnection, ProviderNotOpen, ModelNotStored:
                self.refused[key] = True
        return self.refused[key]

    def agent(self, agent: Agent) -> bool:
        return self(agent.organization_id, agent.model, agent.running_model)


@inject
@singleton
@dataclass
class AgentModelCutoffService:
    """Stops the running Agents and Bots whose Organization can no longer use their model."""

    repository: AgentRepository
    agents: AgentService
    llm_provider_access: LlmProviderAccessLookup
    agent_settings_lookup: AgentSettingsLookupService
    restore_points: RestorePointService

    def stop_cut_off(self, actor_for: Callable[[UUID], ActorIdentity], restart: bool) -> None:
        """Stop every running Agent its Organization can no longer run, recording why: the model it
        runs, or the one it would start on, its own or its default, is on a connection that is gone,
        closed to the Organization or no longer stores it. A pod whose lock is busy, or that is mid managed update, storage move or restore, is left
        to the next call. A pod running only cut-off Bots restarts without them when `restart`, and
        otherwise stops with them."""
        cut_off = _CutOff(self.llm_provider_access, self.agent_settings_lookup)
        pods: dict[UUID, UUID] = {}
        for agent_id, parent_id, organization_id, model, running_model in self.repository.list_running_models():
            if cut_off(organization_id, model, running_model):
                pods.setdefault(parent_id or agent_id, organization_id)
        for pod_id, organization_id in pods.items():
            try:
                self._stop_pod(pod_id, actor_for(organization_id), restart, cut_off)
            except Exception:
                logger.exception("Could not stop the cut-off agents of pod %s", pod_id)

    def _stop_pod(self, pod_id: UUID, actor: ActorIdentity, restart: bool, cut_off: _CutOff) -> None:
        with self.repository.lifecycle_lock(pod_id) as acquired:
            if not acquired:
                logger.info("Agent %s has a lifecycle operation in progress; its cut-off is left", pod_id)
                return
            pod = self.repository.get_by_id(pod_id)
            if pod is None or pod.deleted_at is not None:
                return
            failure = model_unavailable_failure()
            bots = [
                bot
                for bot in self.repository.find_live_bots(pod.id)
                if bot.status == AgentStatus.RUNNING and cut_off.agent(bot)
            ]
            if pod.status != AgentStatus.RUNNING:
                for bot in bots:
                    record_stop(bot, failure)
                    self.agents._save_failure(bot)
                return
            if (
                managed_update_in_flight(pod)
                or storage_move_unfinished(pod)
                or self.restore_points.has_blocking_operation(pod.id)
            ):
                logger.info("Agent %s is being updated, moved or restored; its cut-off is left", pod_id)
                return
            failed_ids = {bot.id for bot in bots}
            if cut_off.agent(pod):
                self.agents._stop_agent_unchecked(pod, actor, failure, {pod.id, *failed_ids})
            elif not bots:
                return
            elif restart and pod.suspended_at is None:
                self.agents._start_agent_unchecked(
                    self.agents._stop_agent_unchecked(pod, actor, failure, failed_ids), actor
                )
            else:
                self.agents._stop_agent_unchecked(pod, actor, failure, failed_ids)
