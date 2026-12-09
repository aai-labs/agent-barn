"""Finishing storage moves nobody is running (AF-500).

A move runs as a background task in one API process. If that process goes, as in a deploy, the
move stops where it was, with the Agent stopped and its files possibly only in its backup. This
sweep takes such a move over and carries it on from that step, as Finish does, so the Agent is
not left stopped until someone notices.

Run on a schedule (the `storage-move-resume` CronJob), or with `--watch` for local development.
Each run takes one move, oldest first, and leaves the rest to the next runs: one move can take as
long as its backup, its restore and a recovery, so a run sized for one never gets killed partway
through a second and charged a try for it. It only takes a move whose task let go of it, or whose heartbeat is older than
STORAGE_MOVE_ABANDONED_SECONDS, and gives up on one after STORAGE_MOVE_MAX_AUTOMATIC_RESUMES
tries, leaving it interrupted for someone to finish. See docs/features/agent-storage-sizes.md.
"""

import argparse
import logging
import time
from dataclasses import dataclass

from injector import inject, singleton

from api.domains.agents.repository import AgentRepository
from api.domains.agents.storage_move import StorageMoveService
from api.domains.events import ActorIdentity, ActorIdentityType

logger = logging.getLogger(__name__)

WATCH_INTERVAL_SECONDS = 300
SWEEP_ACTOR_ID = "storage-move-resume"
# Who the size change is recorded as when the sweep finishes a move.
SWEEP_ACTOR_DISPLAY = "Agent Barn"


@dataclass
class StorageMoveResumeResult:
    resumed: int = 0
    finished: int = 0


@inject
@singleton
@dataclass
class StorageMoveResumeRunner:
    repository: AgentRepository
    moves: StorageMoveService

    def run_once(self) -> StorageMoveResumeResult:
        result = StorageMoveResumeResult()
        for agent_id, organization_id in self.repository.find_abandoned_storage_moves():
            # Another run, or someone pressing Finish, may have taken it since it was listed.
            if not self.repository.resume_storage_move(agent_id, automatic=True):
                continue
            result.resumed += 1
            logger.info("Finishing the interrupted storage move of agent %s", agent_id)
            actor = ActorIdentity(type=ActorIdentityType.SYSTEM, id=SWEEP_ACTOR_ID, organization_id=organization_id)
            self.moves.run(agent_id, actor, SWEEP_ACTOR_DISPLAY)
            agent = self.repository.get_by_id(agent_id)
            if agent is not None and agent.storage_move_step is None:
                result.finished += 1
            else:
                logger.warning("The storage move of agent %s is still interrupted", agent_id)
            break
        logger.info("Storage move resume summary: resumed=%s finished=%s", result.resumed, result.finished)
        return result


def build_runner() -> StorageMoveResumeRunner:
    from api.core.utils import create_injector

    injector = create_injector()
    return injector.get(StorageMoveResumeRunner)


def main() -> None:
    parser = argparse.ArgumentParser(description="Finish storage moves nobody is running.")
    parser.add_argument(
        "--watch", action="store_true", help="Run immediately and every 5 minutes for local development."
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    while True:
        started = time.monotonic()
        try:
            build_runner().run_once()
        except Exception:
            if not args.watch:
                raise
            logger.exception("Resuming storage moves failed; retrying on the next interval.")
        if not args.watch:
            return
        time.sleep(max(0, WATCH_INTERVAL_SECONDS - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
