"""News of a run started from an Agent's chat, posted back into that chat.

When such a run starts waiting for a person, or ends, the Web Chat thread or Slack conversation
it came from gets a short message with the run page link. The message is the platform's, not a
model turn. It is posted only while the Member who started the run still holds `agent.update` on
the Agent and the conversation's Connection is still the Agent's (in Slack, also while the Member
is still linked there and the Connection still allows the conversation), and each piece of news
is posted once however often the run's event is delivered.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any, ClassVar
from uuid import UUID

from injector import inject, singleton

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.communications.models import CommunicationConnection
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.events.catalog import WORKFLOW_CHAT_NEWS_HANDLER, WORKFLOW_RUN_CHANGED
from api.domains.events.handlers import EventDeliveryContext, SupportedEvent
from api.domains.events.models import DomainEventEnvelope
from api.domains.rbac.catalog import PermissionKey
from api.domains.slack_links.service import SlackLinkService, SlackMemberConversation
from api.domains.web_chat.repository import WebChatRepository
from api.domains.workflows.models import WorkflowVersion, allowed_decisions, is_approval
from api.domains.workflows.run_models import WorkflowRun, WorkflowRunChatOrigin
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
    # At an Approval step, what the person may decide; in Slack they can decide by replying.
    decisions: tuple[str, ...] = ()
    link: str = ""


def run_page_url(config: Config, organization_id: UUID, run_id: UUID) -> str:
    return f"{config.web_app_url.rstrip('/')}/dashboard/{organization_id}/workflows?workflowRun={run_id}"


def _short(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


_REPLIES = {"approve": "`approve`", "request_changes": "`changes` <what to fix>", "reject": "`reject` <why>"}


def slack_message(news: RunNews) -> tuple[str, list[dict] | None]:
    """News as a Slack message: its text and, at an Approval step, blocks offering the run page and
    the replies that decide there."""
    text = slack_text(news.text)
    if not news.decisions:
        return text, None
    replies = " · ".join(_REPLIES[decision] for decision in news.decisions if decision in _REPLIES)
    text = f"{text}\n\nOr reply here with {replies}."
    return text, [
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
        {
            "type": "actions",
            "elements": [{"type": "button", "text": {"type": "plain_text", "text": "Open run page"}, "url": news.link}],
        },
    ]


def slack_text(text: str) -> str:
    """News as Slack mrkdwn: Slack's three control characters escaped and **bold** as *bold*."""
    escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"\*\*(.+?)\*\*", r"*\1*", escaped)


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
    # A run titled after its workflow names it once.
    title = f"**{run.title}** ({name})" if run.title and run.title.strip() != name else f"**{name}**"
    if waiting_step_round is not None:
        round_id, index = waiting_step_round
        step = steps[index]
        # A step named after its goal says it already; a different goal says what to check.
        goal = " ".join(str(step["goal"]).split())
        check = f": {_short(goal, 300)}" if goal != step["name"] else "."
        return RunNews(
            key=f"approval-step:{round_id}",
            decisions=tuple(allowed_decisions(step)),
            link=link,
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
    slack_links: SlackLinkService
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
        if scope is None or found is None:
            return
        run, version = found
        web = self.connections.get_active_by_platform_key(run.agent_id, WebPlatformPlugin.key)
        if web is not None and web.id == origin.connection_id:
            news = self._news(run, version, web.organization_id)
            if news is not None:
                self._post_to_web_chat(run, web, origin, news)
            return
        slack = self.slack_links.member_conversation(
            run.agent_id, origin.connection_id, origin.membership_id, origin.location
        )
        if slack is None:
            return
        news = self._news(run, version, scope.organization_id)
        if news is not None:
            self._post_to_slack(run, origin, slack, news)

    def _news(self, run: WorkflowRun, version: WorkflowVersion, organization_id: UUID) -> RunNews | None:
        waiting = self.runs.step_approvals([run.id], waiting_only=True)
        request = self.runs.current_approval(run) if not waiting else None
        records, _ = self.runs.progress(run) if run.state == "SUCCEEDED" else ({}, None)
        return news_of(
            run,
            version,
            records,
            (str(waiting[-1].id), waiting[-1].step_index) if waiting else None,
            (str(request.id), request.state) if request is not None else None,
            run_page_url(self.config, organization_id, run.id),
        )

    def _post_to_web_chat(
        self, run: WorkflowRun, connection: CommunicationConnection, origin: WorkflowRunChatOrigin, news: RunNews
    ) -> None:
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

    def _post_to_slack(
        self, run: WorkflowRun, origin: WorkflowRunChatOrigin, slack: SlackMemberConversation, news: RunNews
    ) -> None:
        # Slack keeps no message of ours to deduplicate against, so the news is claimed first and
        # the claim undone when Slack does not take it, letting the delivery's retry post it.
        if not self.runs.claim_chat_news(run.id, news.key):
            return
        # In a channel the person is named, since the thread may hold others too.
        mention = "" if origin.location.startswith("D") else f"<@{slack.slack_user_id}> "
        text, blocks = slack_message(news)
        if blocks is not None:
            blocks[0]["text"]["text"] = mention + text
        try:
            slack.client.post_message(origin.location, mention + text, origin.thread, blocks)
        except Exception:
            self.runs.release_chat_news(run.id, news.key)
            raise
