import argparse
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid5

from injector import inject, singleton

from api.core.config import Config
from api.domains.analytics.event_handlers import (
    INSTALLATION_GROUP,
    ORGANIZATION_GROUP,
    SOURCE,
    installation_environment,
    installation_name,
)
from api.domains.analytics.repository import InstallationRepository
from api.domains.conversations.repository import ConversationRepository, FirstReply, MessageCount
from api.infrastructure.posthog.client import PostHogClient

logger = logging.getLogger(__name__)

MESSAGE_COUNT_EVENT = "agent.messages.counted"
FIRST_RUN_EVENT = "agent.first_run.completed"
ACTIVATION_EVENT = "user.activation.completed"
MAX_BATCH_SIZE = 500


def previous_hour(now: datetime) -> datetime:
    return now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)


@inject
@singleton
@dataclass
class MessageCountReporter:
    config: Config
    conversation_repository: ConversationRepository
    installation_repository: InstallationRepository
    posthog_client: PostHogClient

    def report(self, hour_start: datetime) -> int:
        if not self.config.is_analytics_enabled:
            return 0
        installation_id = self.installation_repository.get_id()
        messages = [
            self._message(
                row,
                hour_start,
                installation_id,
                installation_name(self.config, installation_id),
                installation_environment(self.config),
            )
            for row in self.conversation_repository.hourly_message_counts(hour_start)
        ]
        for start in range(0, len(messages), MAX_BATCH_SIZE):
            self.posthog_client.send_batch(messages[start : start + MAX_BATCH_SIZE])
        logger.info("Message counts sent: hour=%s events=%s", hour_start.isoformat(), len(messages))
        return len(messages)

    def report_first_replies(self, hour_start: datetime) -> int:
        """Send `agent.first_run.completed` for each Agent whose first reply was stored in the
        hour, as the person who created it, and `user.activation.completed` when that is the
        first reply of any Agent the person created. An Agent with no recorded creator sends
        neither. Ids are stable, so a re-run of the hour repeats them."""
        if not self.config.is_analytics_enabled:
            return 0
        installation_id = self.installation_repository.get_id()
        name = installation_name(self.config, installation_id)
        environment = installation_environment(self.config)
        messages: list[dict[str, Any]] = []
        activated: set[UUID] = set()
        for reply in self.conversation_repository.first_replies(hour_start):
            if reply.created_by_user_id is None:
                continue
            messages.append(
                self._first_reply_message(FIRST_RUN_EVENT, reply, reply.agent_id, installation_id, name, environment)
            )
            if not reply.creator_had_replied and reply.created_by_user_id not in activated:
                activated.add(reply.created_by_user_id)
                messages.append(
                    self._first_reply_message(
                        ACTIVATION_EVENT, reply, reply.created_by_user_id, installation_id, name, environment
                    )
                )
        for start in range(0, len(messages), MAX_BATCH_SIZE):
            self.posthog_client.send_batch(messages[start : start + MAX_BATCH_SIZE])
        logger.info("First replies sent: hour=%s events=%s", hour_start.isoformat(), len(messages))
        return len(messages)

    @staticmethod
    def _first_reply_message(
        event: str,
        reply: FirstReply,
        once_per: UUID,
        installation_id: UUID,
        name: str,
        environment: str,
    ) -> dict[str, Any]:
        return {
            "event": event,
            "distinct_id": str(reply.created_by_user_id),
            "uuid": str(uuid5(installation_id, f"{event}:{once_per}")),
            "timestamp": reply.replied_at.isoformat(),
            "properties": {
                "agent_id": str(reply.agent_id),
                "runtime": reply.runtime,
                "channel": reply.platform,
                "organization_id": str(reply.organization_id),
                "installation_id": str(installation_id),
                "installation_name": name,
                "installation_environment": environment,
                "$groups": {INSTALLATION_GROUP: str(installation_id), ORGANIZATION_GROUP: str(reply.organization_id)},
                "source": SOURCE,
                "$geoip_disable": True,
                "$lib": SOURCE,
            },
        }

    @staticmethod
    def _message(
        row: MessageCount, hour_start: datetime, installation_id: UUID, name: str, environment: str
    ) -> dict[str, Any]:
        direction = row.direction.value
        return {
            "event": MESSAGE_COUNT_EVENT,
            "distinct_id": f"installation:{installation_id}",
            "uuid": str(uuid5(installation_id, f"{row.agent_id}:{row.platform}:{direction}:{hour_start.isoformat()}")),
            "timestamp": hour_start.isoformat(),
            "properties": {
                "agent_id": str(row.agent_id),
                "platform": row.platform,
                "direction": direction,
                "count": row.count,
                "organization_id": str(row.organization_id),
                "installation_id": str(installation_id),
                "installation_name": name,
                "installation_environment": environment,
                "$groups": {INSTALLATION_GROUP: str(installation_id), ORGANIZATION_GROUP: str(row.organization_id)},
                "source": SOURCE,
                "$geoip_disable": True,
                "$lib": SOURCE,
                "$set": {"kind": "installation"},
            },
        }


def main() -> None:
    from api.core.utils import create_injector

    argparse.ArgumentParser(description="Send the previous hour's message counts to product analytics.").parse_args()
    logging.basicConfig(level=logging.INFO)
    reporter = create_injector().get(MessageCountReporter)
    hour = previous_hour(datetime.now(UTC))
    reporter.report(hour)
    reporter.report_first_replies(hour)
