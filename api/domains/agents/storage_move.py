"""Moving an Agent's data to a volume of another size (AF-500).

A Kubernetes volume claim never shrinks, so a smaller size means a new volume. A move stops the
Agent, backs its files up as a restore point, deletes its volume and creates it again at the new
size under the same name, restores the files onto it, records the size and starts the Agent
again. It runs as a background task holding the move on the Agent row (see
`AgentRepository.claim_storage_move`), and records each step before taking it, so a move whose
process died says where it stopped and can be resumed from there.

Only a definite failure changes course. Before the old volume is deleted, one leaves the Agent as
it was and starts it again. After, the files exist only in the backup: a failed restore puts the
volume back at its old size and restores the files onto that instead. Anything in doubt, such as
a Job still running when the wait ends, stops the move where it is, interrupted, with the backup
kept, so nothing is undone on a guess and the Agent never starts on an empty volume.

See docs/features/agent-storage-sizes.md.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid7

from fastapi import HTTPException, status
from injector import inject, singleton
from kubernetes.client.exceptions import ApiException

from api.core.config import Config
from api.domains.agent_storage_sizes.lookup import AgentStorageSizeLookupService
from api.domains.agent_storage_sizes.models import GIB
from api.domains.agents.models import (
    Agent,
    AgentStatus,
    RestorePointStatus,
    StorageMoveOutcome,
    StorageMoveStep,
)
from api.domains.agents.repository import AgentRepository, AgentStorageSizeSetByPlatform
from api.domains.agents.service import AgentService
from api.domains.agents.storage_capacity import move_limit_bytes
from api.domains.events import ActorIdentity, EventDeliveryDispatcher
from api.domains.restore_points.service import RestorePointService

logger = logging.getLogger(__name__)

NOT_STOPPED_DETAIL = "The Agent could not be stopped to move its files."
BACKUP_FAILED_DETAIL = "The backup of the Agent's files could not be taken."
UNMEASURED_DETAIL = "The backup did not say how much space the Agent's files need."
UNREAD_VOLUME_DETAIL = "How much storage the Agent has now could not be read."
VOLUME_REFUSED_DETAIL = "The new storage could not be created."
RESTORE_FAILED_DETAIL = "The Agent's files could not be put on the new storage."
NOT_STARTED_DETAIL = "The Agent did not start again on its new storage. Its backup is kept."


def _gibibytes(storage_bytes: int) -> str:
    return f"{storage_bytes / GIB:.1f} GiB"


@inject
@singleton
@dataclass
class StorageMoveService:
    config: Config
    repository: AgentRepository
    agents: AgentService
    restore_points: RestorePointService
    agent_storage_sizes: AgentStorageSizeLookupService
    event_delivery_dispatcher: EventDeliveryDispatcher

    def run(self, agent_id: UUID, actor: ActorIdentity, actor_display: str) -> None:
        """Carry a claimed or resumed move from the step it has reached to its end.

        `actor` is who asked for the move, or for it to be finished: the size change and the
        backup are recorded as theirs. Whatever else stops the task, the heartbeat is released,
        so a move that did not end reads as interrupted at once. Once the move has ended the
        task leaves the row alone: another move may already have been claimed on it.
        """
        ended = False
        try:
            ended = self._advance(agent_id, actor, actor_display)
        except Exception:
            logger.exception("The storage move of agent %s stopped before it finished", agent_id)
        finally:
            if not ended:
                self.repository.release_storage_move(agent_id)

    def _advance(self, agent_id: UUID, actor: ActorIdentity, actor_display: str) -> bool:
        """Take the move's steps until one ends it. Each step says whether it did, so a move
        claimed once this one has ended is never taken for its next step."""
        steps: dict[StorageMoveStep, Callable[[Agent, ActorIdentity, str], bool]] = {
            StorageMoveStep.CAPTURING: self._capture,
            StorageMoveStep.REPLACING: self._replace,
            StorageMoveStep.RESTORING: self._restore,
            StorageMoveStep.STARTING: self._start,
            StorageMoveStep.RECOVERING: self._recover,
        }
        while True:
            agent = self.repository.get_by_id(agent_id)
            if agent is None or agent.storage_move_step is None:
                return True
            step = agent.storage_move_step
            if steps[step](agent, actor, actor_display):
                return True
            after = self.repository.get_by_id(agent_id)
            if after is not None and after.storage_move_step == step:
                raise RuntimeError(f"The storage move of agent {agent_id} did not leave step {step.value}")

    # --- before the old volume is deleted: a failure leaves the Agent as it was ----------

    def _capture(self, agent: Agent, actor: ActorIdentity, actor_display: str) -> bool:
        # The backup is named on the Agent before it is taken, so a move that stops in between
        # finds the one it started, or none and takes it then, and never takes a second.
        backup_id = agent.storage_move_restore_point_id
        if backup_id is None:
            backup_id = uuid7()
            self.repository.record_storage_move_step(agent.id, StorageMoveStep.CAPTURING, restore_point_id=backup_id)
        if not self.restore_points.storage_move_backup_exists(agent.id, backup_id):
            try:
                self.agents.stop_for_storage_move(agent.id, actor)
            except Exception:
                # Another lifecycle operation holding the Agent, or one that would not stop.
                logger.exception("The storage move of agent %s could not stop it", agent.id)
                self._end_unchanged(agent, actor, StorageMoveOutcome.NOT_STOPPED, NOT_STOPPED_DETAIL)
                self.repository.forget_storage_move_backup(agent.id, backup_id)
                return True
            try:
                self.restore_points.capture_for_storage_move(agent.id, actor, actor_display, restore_point_id=backup_id)
            except Exception:
                logger.exception("The storage move of agent %s could not back its files up", agent.id)
                self._end_unchanged(agent, actor, StorageMoveOutcome.BACKUP_FAILED, BACKUP_FAILED_DETAIL)
                if not self.restore_points.storage_move_backup_exists(agent.id, backup_id):
                    self.repository.forget_storage_move_backup(agent.id, backup_id)
                return True
        # Once a backup is under way its Job may be reading the volume: a wait that ends without
        # its result stops the move here, interrupted, and the Agent is not started on a guess.
        backup = self.restore_points.wait_until_terminal(
            agent.id,
            backup_id,
            timeout_seconds=self.config.restore_point_capture_timeout_seconds,
            on_poll=self._beat(agent.id),
        )
        if backup.status != RestorePointStatus.READY:
            return self._end_unchanged(
                agent, actor, StorageMoveOutcome.BACKUP_FAILED, backup.failure_reason or BACKUP_FAILED_DETAIL
            )
        target = self.agent_storage_sizes.resolve(agent.storage_move_target_size_id)
        if backup.content_bytes is None:
            return self._end_unchanged(agent, actor, StorageMoveOutcome.BACKUP_FAILED, UNMEASURED_DETAIL, backup.id)
        if backup.content_bytes > move_limit_bytes(target.storage_bytes):
            reason = (
                f"The Agent's files take {_gibibytes(backup.content_bytes)}, too much for "
                f"{target.name} ({_gibibytes(target.storage_bytes)}) to leave room to keep working."
            )
            return self._end_unchanged(agent, actor, StorageMoveOutcome.TOO_LARGE, reason, backup.id)
        # Recovery puts the volume back at this size, so it is read before the volume goes.
        current_size = self.agents.volume_storage_bytes(agent.id) or agent.provisioned_storage_bytes
        if current_size is None:
            return self._end_unchanged(agent, actor, StorageMoveOutcome.MOVE_FAILED, UNREAD_VOLUME_DETAIL, backup.id)
        self.repository.record_provisioned_storage(agent.id, current_size)
        self.repository.record_storage_move_step(agent.id, StorageMoveStep.REPLACING)
        return False

    def _end_unchanged(
        self,
        agent: Agent,
        actor: ActorIdentity,
        outcome: StorageMoveOutcome,
        reason: str,
        backup_id: UUID | None = None,
    ) -> bool:
        """End a move that never touched the volume: the Agent runs again if it was running, and
        its backup is no use.

        The backup goes last. Until the move is recorded as ended, resuming it finds the backup
        and ends the same way; once it is, a backup left behind is only a restore point to remove.
        """
        # One that never stopped, as when the stop itself failed, is left running as it is.
        current = self.repository.get_by_id(agent.id)
        restarted = True
        if agent.storage_move_restart and current is not None and current.status != AgentStatus.RUNNING:
            restarted = self.agents.start_for_storage_move(agent.id, actor)
        self.repository.finish_storage_move(agent.id, outcome, failure_reason=reason)
        if not restarted:
            self._report_failed_start(agent.id)
        if backup_id is not None:
            self.restore_points.discard_storage_move_backup(agent.id, backup_id)
            self.repository.forget_storage_move_backup(agent.id, backup_id)
        return True

    def _report_failed_start(self, agent_id: UUID) -> None:
        try:
            self.event_delivery_dispatcher.enqueue_immediate(self.repository.record_failure_if_down(agent_id))
        except Exception:
            logger.exception("Could not report that agent %s did not start after its storage move", agent_id)

    # --- after it: the files are in the backup until a restore succeeds ------------------

    def _replace(self, agent: Agent, actor: ActorIdentity, actor_display: str) -> bool:
        target = self.agent_storage_sizes.resolve(agent.storage_move_target_size_id)
        try:
            self.agents.replace_volume(agent.id, target.storage_bytes)
        except ApiException:
            logger.exception("The cluster refused the new volume of agent %s", agent.id)
            self.repository.record_storage_move_step(
                agent.id, StorageMoveStep.RECOVERING, failure_reason=VOLUME_REFUSED_DETAIL
            )
            return False
        self.repository.record_storage_move_step(agent.id, StorageMoveStep.RESTORING)
        return False

    def _restore(self, agent: Agent, actor: ActorIdentity, actor_display: str) -> bool:
        failure = self._restore_backup(agent, actor, actor_display)
        if failure is None:
            self.repository.record_storage_move_step(agent.id, StorageMoveStep.STARTING)
        else:
            self.repository.record_storage_move_step(agent.id, StorageMoveStep.RECOVERING, failure_reason=failure)
        return False

    def _start(self, agent: Agent, actor: ActorIdentity, actor_display: str) -> bool:
        # What the new volume asks for, rather than the size read again now: a Platform
        # Administrator may have edited it, or changed the default, while the files moved.
        volume_bytes = self.agents.volume_storage_bytes(agent.id)
        if volume_bytes is None:
            volume_bytes = self.agent_storage_sizes.resolve(agent.storage_move_target_size_id).storage_bytes
        self.repository.record_provisioned_storage(agent.id, volume_bytes)
        # How full the old volume was, and the alert it raised, no longer describe the Agent:
        # the new volume is measured, and alerts, afresh.
        self.repository.forget_volume_state(agent.id)
        self._record_size(agent, actor, actor_display)
        backup_id = agent.storage_move_restore_point_id
        if agent.storage_move_restart and not self.agents.start_for_storage_move(agent.id, actor):
            self.repository.finish_storage_move(
                agent.id, StorageMoveOutcome.SUCCEEDED, failure_reason=NOT_STARTED_DETAIL
            )
            self._report_failed_start(agent.id)
            return True
        if backup_id is not None:
            self.restore_points.discard_storage_move_backup(agent.id, backup_id)
        self.repository.finish_storage_move(agent.id, StorageMoveOutcome.SUCCEEDED, backup_removed=True)
        return True

    def _record_size(self, agent: Agent, actor: ActorIdentity, actor_display: str) -> None:
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent.id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent.id)
            if current is None:
                return
            try:
                result = self.repository.set_agent_storage_size_with_event(
                    current,
                    agent.storage_move_target_size_id,
                    actor=actor,
                    actor_display=actor_display,
                    by_platform=agent.storage_move_by_platform,
                    chosen_earlier=True,
                )
            except AgentStorageSizeSetByPlatform:
                # A Platform Administrator's override landed during the move. It stands; the
                # volume it gets is settled at the next start.
                logger.warning("Agent %s was given a storage size by the platform while it moved", agent.id)
                return
        if result is not None:
            self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)

    def _recover(self, agent: Agent, actor: ActorIdentity, actor_display: str) -> bool:
        """Put the volume back at the size it had, with the files on it. A failure here raises,
        leaving the move interrupted here: resuming it tries the recovery again."""
        previous_size = agent.provisioned_storage_bytes
        if previous_size is None:
            raise RuntimeError(f"The storage move of agent {agent.id} does not know the volume's old size")
        if not self._earlier_recovery_restored(agent):
            self.agents.replace_volume(agent.id, previous_size)
            failure = self._restore_backup(agent, actor, actor_display)
            if failure is not None:
                raise RuntimeError(f"The storage move of agent {agent.id} could not recover: {failure}")
        restarted = not agent.storage_move_restart or self.agents.start_for_storage_move(agent.id, actor)
        self.repository.finish_storage_move(
            agent.id, StorageMoveOutcome.MOVE_FAILED, failure_reason=agent.storage_move_failure_reason
        )
        if not restarted:
            self._report_failed_start(agent.id)
        return True

    def _earlier_recovery_restored(self, agent: Agent) -> bool:
        """Whether a recovery an earlier attempt started has put the files back, so they are kept.

        The move only reaches RECOVERING once its own restore has ended, so a restore still running
        here is the recovery's, onto the volume already put back at its old size. Replacing that
        volume first would delete it under the Job. Waiting that runs out raises: it may yet end.
        """
        backup_id = agent.storage_move_restore_point_id
        if backup_id is None or not self.restore_points.storage_move_restore_running(agent.id, backup_id):
            return False
        earlier = self.restore_points.wait_until_terminal(
            agent.id,
            backup_id,
            timeout_seconds=self.config.restore_point_restore_timeout_seconds,
            on_poll=self._beat(agent.id),
        )
        return earlier.status == RestorePointStatus.READY

    def _restore_backup(self, agent: Agent, actor: ActorIdentity, actor_display: str) -> str | None:
        """Restore the move's backup onto the Agent's volume. None when it succeeded, else why
        it failed. A wait that runs out raises: the restore may yet finish."""
        backup_id = agent.storage_move_restore_point_id
        if backup_id is None:
            raise RuntimeError(f"The storage move of agent {agent.id} has no backup to restore")
        timeout = self.config.restore_point_restore_timeout_seconds
        # A resumed move first lets a restore an earlier attempt started finish.
        earlier = self.restore_points.wait_until_terminal(
            agent.id, backup_id, timeout_seconds=timeout, on_poll=self._beat(agent.id)
        )
        if earlier.status == RestorePointStatus.FAILED:
            self.restore_points.reopen_failed_restore(backup_id)
        try:
            self.restore_points.restore_for_storage_move(agent.id, backup_id, actor, actor_display)
        except HTTPException as exc:
            if exc.status_code < status.HTTP_500_INTERNAL_SERVER_ERROR:
                raise
            return str(exc.detail)
        restored = self.restore_points.wait_until_terminal(
            agent.id, backup_id, timeout_seconds=timeout, on_poll=self._beat(agent.id)
        )
        if restored.status == RestorePointStatus.READY:
            return None
        self.restore_points.reopen_failed_restore(backup_id)
        return restored.failure_reason or RESTORE_FAILED_DETAIL

    def _beat(self, agent_id: UUID) -> Callable[[], None]:
        return lambda: self.repository.beat_storage_move(agent_id)
