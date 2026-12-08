"""Idle autostop: stop running Agents nobody has used for their Organization's idle window.

Run by the `agent-autostop` CronJob, and locally by the compose service of the same name
with `--watch`. Called as
`python -c "from api.domains.agents.idle_autostop import main; main()"`, not `python -m`,
for the reason the cost sync gives. See docs/features/agents.md#idle-autostop.
"""

import argparse
import logging
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from injector import inject, singleton
from pydantic import BaseModel

from api.domains.activity.repository import ActivityRepository
from api.domains.agent_settings.lookup import AgentSettingsLookupService
from api.domains.agent_settings.models import IdleAutostopPolicy
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent, AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService
from api.domains.auth.models import CurrentUserContext
from api.domains.conversations.repository import ConversationRepository
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import AuthorizationScope

logger = logging.getLogger(__name__)

IDLE_AUTOSTOP_ACTOR = ActorIdentity(type=ActorIdentityType.SYSTEM, id="idle-autostop")

WATCH_INTERVAL_SECONDS = 86_400


def last_used_at(
    started_at: datetime | None,
    message_times: Iterable[datetime | None],
    call_times: Iterable[datetime | None],
) -> datetime | None:
    """The latest sign the Agent was in use: its start, a Conversation Message either way, or a
    successful model call. None when its start is not known."""
    if started_at is None:
        return None
    return max([started_at, *(t for t in message_times if t is not None), *(t for t in call_times if t is not None)])


def is_idle(last_used: datetime | None, policy: IdleAutostopPolicy, now: datetime) -> bool:
    """Whether idle autostop stops an Agent last used at `last_used`. Never when the policy is
    off, or when its start is not known: a stop nobody can explain is worse than a pod kept."""
    if not policy.enabled or last_used is None:
        return False
    return now - last_used >= timedelta(days=policy.idle_days)


def stops_after(last_used: datetime | None, policy: IdleAutostopPolicy) -> datetime | None:
    """When an Agent last used at `last_used` becomes idle; the first sweep at or after it stops
    the Agent. None when it never will."""
    if not policy.enabled or last_used is None:
        return None
    return last_used + timedelta(days=policy.idle_days)


class AgentIdleAutostopRead(BaseModel):
    """When idle autostop would stop an Agent nobody uses from now on."""

    #: Whether idle autostop is on for the Agent's Organization.
    enabled: bool
    idle_days: int
    #: The latest of its start, a message either way and a model call, its Bots' included.
    #: None while it does not apply.
    last_used_at: datetime | None = None
    #: When it becomes idle; the daily sweep stops it at its first run from then. None when
    #: it will not be stopped for being idle: autostop is off, the Agent is not running, is
    #: held, is a Bot (its parent's use decides), or its start is not known.
    stops_after: datetime | None = None


@dataclass(frozen=True)
class IdleAutostopSummary:
    checked: int
    stopped: int
    busy: int
    failures: int

    @property
    def failed(self) -> bool:
        """Nothing could be stopped and something failed: most likely the run itself is broken
        (cluster access, the database), not one Agent. Failing the Job says so, where a
        partial failure, retried by the next run, does not."""
        return self.failures > 0 and self.stopped == 0


@inject
@singleton
@dataclass
class IdleAutostopService:
    """Background work with no caller: each Organization's Agents are read under that
    Organization's own scope, and each stop is audited as `agent.stopped` by
    `IDLE_AUTOSTOP_ACTOR`."""

    agents: AgentService
    agent_repository: AgentRepository
    agent_settings: AgentSettingsLookupService
    conversation_repository: ConversationRepository
    activity_repository: ActivityRepository
    authorization: AgentAuthorization

    def forecast(self, agent_id: UUID, context: CurrentUserContext) -> AgentIdleAutostopRead:
        """What the sweep would do with the Agent, from what is recorded now. Needs `activity.read`
        on it, since the answer says when it was last used."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        policy = self.agent_settings.resolve_idle_autostop(agent.organization_id)
        read = AgentIdleAutostopRead(enabled=policy.enabled, idle_days=policy.idle_days)
        if (
            not policy.enabled
            or agent.parent_agent_id is not None
            or agent.status != AgentStatus.RUNNING
            or agent.suspended_at is not None
            or agent.quarantined_at is not None
        ):
            return read
        last_used = self._last_used(agent)
        return read.model_copy(update={"last_used_at": last_used, "stops_after": stops_after(last_used, policy)})

    def run(self, now: datetime | None = None) -> IdleAutostopSummary:
        checked = stopped = busy = failures = 0
        for organization_id, agent_ids in self.agent_repository.list_running_for_idle_autostop().items():
            try:
                policy = self.agent_settings.resolve_idle_autostop(organization_id)
            except Exception:
                logger.exception("Could not read the idle autostop policy of organization %s", organization_id)
                failures += len(agent_ids)
                continue
            if not policy.enabled:
                continue
            for agent_id in agent_ids:
                checked += 1
                try:
                    outcome = self.agents.stop_if_idle(
                        agent_id,
                        IDLE_AUTOSTOP_ACTOR,
                        policy.idle_days,
                        lambda agent, policy=policy: self._still_idle(agent, policy, now or datetime.now(UTC)),
                    )
                except Exception:
                    logger.exception("Could not stop idle agent %s", agent_id)
                    failures += 1
                    continue
                if outcome is None:
                    busy += 1
                    logger.info("Idle agent %s is busy; the next sweep checks it again", agent_id)
                elif outcome:
                    stopped += 1
                    logger.info(
                        "Stopped agent %s of organization %s: unused for %d days",
                        agent_id,
                        organization_id,
                        policy.idle_days,
                    )
        return IdleAutostopSummary(checked=checked, stopped=stopped, busy=busy, failures=failures)

    def _still_idle(self, agent: Agent, policy: IdleAutostopPolicy, now: datetime) -> bool:
        """Read under the Agent's lifecycle lock."""
        return is_idle(self._last_used(agent), policy, now)

    def _last_used(self, agent: Agent) -> datetime | None:
        """A parent's Bots run in its pod and stop with it, so their use counts as the parent's."""
        ids = [agent.id, *(bot.id for bot in self.agent_repository.find_live_bots(agent.id))]
        scope = AuthorizationScope(organization_id=agent.organization_id)
        return last_used_at(
            agent.started_at,
            self._times(self.conversation_repository.latest_message_times_for_agents(ids, scope), ids),
            self._times(self.activity_repository.latest_call_times_for_agents(ids, scope), ids),
        )

    @staticmethod
    def _times(times: dict[UUID, datetime], ids: Sequence[UUID]) -> list[datetime | None]:
        return [times.get(agent_id) for agent_id in ids]


def main() -> None:
    parser = argparse.ArgumentParser(description="Stop running Agents nobody has used for their idle window.")
    parser.add_argument("--watch", action="store_true", help="Run now and once a day, for local development.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    from api.core.utils import create_injector

    service = create_injector().get(IdleAutostopService)
    while True:
        started = time.monotonic()
        try:
            summary = service.run()
            logger.info(
                "Checked %d agents: %d stopped, %d busy, %d failed",
                summary.checked,
                summary.stopped,
                summary.busy,
                summary.failures,
            )
            # A failed or busy Agent is retried by the next run; failing the Job for one would
            # only make Kubernetes restart it and check every other Agent again. A run where
            # nothing could be stopped fails, so a broken sweep shows as a failing CronJob
            # instead of autostop going quietly off.
            if summary.failed and not args.watch:
                raise SystemExit(1)
        except Exception:
            if not args.watch:
                raise
            logger.exception("Idle autostop failed; retrying on the next interval.")
        if not args.watch:
            return
        time.sleep(max(0, WATCH_INTERVAL_SECONDS - (time.monotonic() - started)))
