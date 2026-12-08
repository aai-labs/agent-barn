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

from api.domains.activity.repository import ActivityRepository
from api.domains.agent_settings.lookup import AgentSettingsLookupService
from api.domains.agent_settings.models import IdleAutostopPolicy
from api.domains.agents.models import Agent
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService
from api.domains.conversations.repository import ConversationRepository
from api.domains.events import ActorIdentity, ActorIdentityType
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


@dataclass(frozen=True)
class IdleAutostopSummary:
    checked: int
    stopped: int
    busy: int
    failures: int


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
        """Read under the Agent's lifecycle lock. A parent's Bots run in its pod and stop with it,
        so their use counts as the parent's."""
        ids = [agent.id, *(bot.id for bot in self.agent_repository.find_live_bots(agent.id))]
        scope = AuthorizationScope(organization_id=agent.organization_id)
        return is_idle(
            last_used_at(
                agent.started_at,
                self._times(self.conversation_repository.latest_message_times_for_agents(ids, scope), ids),
                self._times(self.activity_repository.latest_call_times_for_agents(ids, scope), ids),
            ),
            policy,
            now,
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
            # A failed or busy Agent is retried by the next run; failing the Job would only
            # make Kubernetes restart it and check every other Agent again.
        except Exception:
            if not args.watch:
                raise
            logger.exception("Idle autostop failed; retrying on the next interval.")
        if not args.watch:
            return
        time.sleep(max(0, WATCH_INTERVAL_SECONDS - (time.monotonic() - started)))
