"""News of a run started from an Agent's chat, posted back into that chat.

When such a run starts waiting for a person, or ends, the Agent's Web Chat thread it came from
gets a short message with the run page link. The message is the platform's, not a model turn.
It is posted only while the Member who started the run still holds `agent.update` on the Agent
and the conversation's Web Chat Connection is still the Agent's, and each piece of news is
posted once however often the run's event is delivered.
"""

import logging
from dataclasses import dataclass
from typing import Any, ClassVar
from uuid import UUID

from injector import inject, singleton

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.events.catalog import WORKFLOW_CHAT_NEWS_HANDLER, WORKFLOW_RUN_CHANGED
from api.domains.events.handlers import EventDeliveryContext, SupportedEvent
from api.domains.events.models import DomainEventEnvelope
from api.domains.rbac.catalog import PermissionKey
from api.domains.web_chat.repository import WebChatRepository
from api.domains.workflows.models import WorkflowVersion, is_approval
from api.domains.workflows.run_models import WorkflowRun
from api.domains.workflows.run_repository import WorkflowRunRepository
from api.infrastructure.communication_signals import (
    CommunicationSignal,
    CommunicationSignalBus,
    CommunicationSignalType,
)

logger = logging.getLogger(__name__)

RESULT_CHARS = 1500


@dataclass(frozen=True)
class RunNews:
    # Posted once per key and run: one message per waiting decision and per ending.
    key: str
    text: str


def run_page_url(config: Config, organization_id: UUID, run_id: UUID) -> str:
    return f"{config.web_app_url.rstrip('/')}/dashboard/{organization_id}/workflows?workflowRun={run_id}"


def _short(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def news_of(
    run: WorkflowRun,
    version: WorkflowVersion,
    records: dict[int, dict[str, Any]],
    waiting_step_round: tuple[str, int] | None,
    command_request: tuple[str, str] | None,
    link: str,
) -> RunNews | None:
    """What to tell the chat about the run as it is now, or None when there is nothing new to say.

    `waiting_step_round` is (round id, step index) of a waiting Approval step; `command_request`
    is (request id, state) of the current step's command approval.
    """
    steps = version.snapshot["steps"]
    name = version.snapshot["name"]
    title = f"**{run.title}** ({name})" if run.title else f"**{name}**"
    if waiting_step_round is not None:
        round_id, index = waiting_step_round
        step = steps[index]
        # A step named after its goal says it already; a different goal says what to check.
        goal = " ".join(str(step["goal"]).split())
        check = f": {_short(goal, 300)}" if goal != step["name"] else "."
        return RunNews(
            key=f"approval-step:{round_id}",
            text=(
                f"{title} is waiting for your decision at step {index + 1}, “{step['name']}”{check}"
                f"\n\nDecide on the run page: {link}"
            ),
        )
    if command_request is not None and command_request[1] in {"LIVE", "PARKED"}:
        index = run.next_step
        return RunNews(
            key=f"command:{command_request[0]}",
            text=(
                f"{title} needs your approval to run a command at step {index + 1}, “{steps[index]['name']}”."
                f"\n\nApprove or decline on the run page: {link}"
            ),
        )
    if run.state == "SUCCEEDED":
        last = max(index for index, step in enumerate(steps) if not is_approval(step))
        summary = records.get(last, {}).get("summary")
        result = f"\n\n{_short(summary, RESULT_CHARS)}" if isinstance(summary, str) and summary.strip() else ""
        return RunNews(key="succeeded", text=f"{title} finished.{result}\n\nDetails and files: {link}")
    if run.state == "REJECTED":
        reason = f" {run.reason}" if run.reason else ""
        return RunNews(key="rejected", text=f"{title} was rejected and stopped.{reason}\n\nRun page: {link}")
    if run.state in {"FAILED", "BLOCKED"}:
        reason = f" {_short(run.reason, 500)}" if run.reason else ""
        ending = "failed" if run.state == "FAILED" else "stopped and needs attention"
        return RunNews(key=run.state.lower(), text=f"{title} {ending}.{reason}\n\nRun page: {link}")
    if run.state == "CANCELLED":
        return RunNews(key="cancelled", text=f"{title} was cancelled.\n\nRun page: {link}")
    return None


@inject
@singleton
@dataclass
class WorkflowChatNewsHandler:
    runs: WorkflowRunRepository
    authorization: AgentAuthorization
    connections: CommunicationConnectionRepository
    web_chat: WebChatRepository
    signals: CommunicationSignalBus
    config: Config
    name: ClassVar[str] = WORKFLOW_CHAT_NEWS_HANDLER
    supported_events: ClassVar[tuple[SupportedEvent, ...]] = (SupportedEvent(WORKFLOW_RUN_CHANGED, 1),)

    def handle(self, event: DomainEventEnvelope, context: EventDeliveryContext) -> None:
        run_id = UUID(str(event.payload["run_id"]))
        origin = self.runs.chat_origin(run_id)
        if origin is None or origin.membership_id is None or origin.connection_id is None:
            return
        # The Member who started the run must still be able to work with its Agent: their own
        # scope reads the run, so a Member who lost access finds nothing and nothing is posted.
        scope = self.authorization.membership_scope(origin.membership_id, PermissionKey.AGENT_UPDATE)
        found = self.runs.get(run_id, scope) if scope is not None else None
        if found is None:
            return
        run, version = found
        connection = self.connections.get_active_by_platform_key(run.agent_id, WebPlatformPlugin.key)
        if connection is None or connection.id != origin.connection_id:
            return
        waiting = self.runs.step_approvals([run.id], waiting_only=True)
        request = self.runs.current_approval(run) if not waiting else None
        records, _ = self.runs.progress(run) if run.state == "SUCCEEDED" else ({}, None)
        news = news_of(
            run,
            version,
            records,
            (str(waiting[-1].id), waiting[-1].step_index) if waiting else None,
            (str(request.id), request.state) if request is not None else None,
            run_page_url(self.config, connection.organization_id, run.id),
        )
        if news is None:
            return
        posted = self.web_chat.post_agent_message(
            agent_id=run.agent_id,
            connection_id=connection.id,
            channel_id=origin.location,
            thread_id=origin.thread,
            content=news.text,
            message_key=f"workflow-run:{run.id}:{news.key}",
        )
        if posted:
            try:
                self.signals.publish(run.agent_id, CommunicationSignal(type=CommunicationSignalType.MESSAGE_CHANGED))
            except Exception:
                # The message is stored; an open chat shows it on its next refresh.
                logger.warning("Could not signal Web Chat about news of run %s", run.id)
