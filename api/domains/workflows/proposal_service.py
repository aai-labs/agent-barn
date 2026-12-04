"""Workflow Proposals: an Agent proposes, and only the Member it is chatting with confirms.

An Agent asking to create a workflow or start a run for the Member it is chatting with gets a
proposal instead. Agent Barn posts the proposal into the conversation it came from, so the Member
sees exactly what would happen, and does it only once that Member confirms it themselves: signed in
on the web (the Web Chat card or the proposal's page), or in Slack with a `confirm` reply that
Agent Barn reads from Slack. A proposal lapses after 30 minutes; a newer one in the same
conversation replaces it.
"""

import hashlib
import html
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from fastapi import HTTPException
from injector import inject, singleton

from api.core.config import Config
from api.domains.agents.models import Agent
from api.domains.auth.models import CredentialClass, CurrentUserContext
from api.domains.chat_grants.contract import ChatOrigin, ChattingMember
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.slack_links.service import SlackLinkService
from api.domains.web_chat.repository import WebChatRepository
from api.domains.workflows.chat_news import slack_text
from api.domains.workflows.models import WorkflowCreate, WorkflowDraft, is_approval
from api.domains.workflows.proposal_models import (
    PROPOSAL_LIFETIME,
    AgentWorkflowProposalRead,
    ConfirmedIn,
    ProposalInputRead,
    ProposalKind,
    ProposalState,
    WorkflowProposal,
    WorkflowProposalRead,
)
from api.domains.workflows.proposal_repository import ProposalView, WorkflowProposalRepository
from api.domains.workflows.repository import WorkflowConflict
from api.domains.workflows.run_models import ChatStart, InputValue, WorkflowRunCreate
from api.domains.workflows.run_service import WorkflowRunService
from api.domains.workflows.service import WorkflowService
from api.infrastructure.communication_signals import (
    CommunicationSignal,
    CommunicationSignalBus,
    CommunicationSignalType,
)

logger = logging.getLogger(__name__)

_MENTION = re.compile(r"<[@!][^>]*>")
# The reply that confirms in Slack: its first word, standing alone.
_CONFIRM = re.compile(r"confirm(ed)?(?=$|[\s:,.;!])", re.IGNORECASE)
CONFIRM_WORD = "confirm"
_REPLACED_OUTCOME = "A newer proposal replaced this one; nothing was done."
_SHOWN_INPUT_CHARS = 300


def proposal_page_path(organization_id: UUID, proposal_id: UUID) -> str:
    """The web page where the Member sees a proposal and confirms or cancels it."""
    return f"/dashboard/{organization_id}/workflows?workflowProposal={proposal_id}"


def confirms(text: str) -> bool:
    """Whether a Slack reply confirms: its first word after any mentions is `confirm` (or `confirmed`)."""
    return _CONFIRM.match(html.unescape(_MENTION.sub(" ", text)).strip()) is not None


def _request_hash(proposal: WorkflowProposal) -> str:
    """What makes two proposals the same. A draft's step ids are left out: an Agent asking again
    makes new ones for the same steps."""
    payload = proposal.payload
    if "draft" in payload:
        steps = [{key: value for key, value in step.items() if key != "id"} for step in payload["draft"]["steps"]]
        payload = {**payload, "draft": {**payload["draft"], "steps": steps}}
    identity = [
        proposal.kind,
        str(proposal.membership_id),
        str(proposal.connection_id),
        proposal.location,
        proposal.thread,
        str(proposal.workflow_id),
        str(proposal.version_id),
        payload,
    ]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


@inject
@singleton
@dataclass
class WorkflowProposalService:
    repository: WorkflowProposalRepository
    workflows: WorkflowService
    runs: WorkflowRunService
    connections: CommunicationConnectionRepository
    web_chat: WebChatRepository
    slack_links: SlackLinkService
    signals: CommunicationSignalBus
    config: Config

    # What an Agent proposes for the Member it is chatting with.

    def propose_workflow(
        self, member: ChattingMember, draft: WorkflowDraft, client_request_id: UUID | None
    ) -> AgentWorkflowProposalRead:
        """A new workflow, saved as the Member's own with the Agent as its default Agent once confirmed."""
        agent, context = member.agent, member.context
        self.workflows.check_create(
            agent.organization_id, WorkflowCreate(draft=draft, default_agent_id=agent.id), context
        )
        proposal = self._new(
            member, "create_workflow", {"draft": draft.model_dump(mode="json")}, client_request_id or uuid4()
        )
        return self._agent_read(self._propose(member, proposal))

    def propose_run(
        self,
        member: ChattingMember,
        workflow_id: UUID,
        version_id: UUID,
        title: str | None,
        inputs: dict[str, InputValue],
        client_request_id: UUID,
    ) -> AgentWorkflowProposalRead:
        """A run as the Agent being chatted with, started once confirmed."""
        start = WorkflowRunCreate(
            workflow_id=workflow_id,
            agent_id=member.agent.id,
            version_id=version_id,
            title=title,
            client_request_id=client_request_id,
            inputs=inputs,
        )
        self.runs.check_start(start, member.context)
        payload = {"title": title, "inputs": start.model_dump(mode="json")["inputs"]}
        proposal = self._new(member, "start_run", payload, client_request_id, workflow_id, version_id)
        return self._agent_read(self._propose(member, proposal))

    def get_for_agent(self, member: ChattingMember, proposal_id: UUID) -> AgentWorkflowProposalRead:
        return self._agent_read(self._members_view(member, proposal_id))

    def confirm_from_slack(self, member: ChattingMember, proposal_id: UUID) -> AgentWorkflowProposalRead:
        """Confirms on the Member's own `confirm` reply in Slack, which Agent Barn reads from Slack.

        Only a reply in the conversation and thread Agent Barn posted the proposal to, written after
        that post, by the Member it was proposed for. The Agent only passes the reply on.
        """
        view = self._members_view(member, proposal_id)
        proposal, page = view.proposal, self._page_url(view)
        # Passing on the same confirmation again reports what it did.
        if proposal.state == "CONFIRMED":
            return self._agent_read(view)
        self._require_pending(view)
        here = member.origin
        # Agent Barn posted it in Web Chat: the person confirms on its card, signed in.
        if proposal.slack_ts is None:
            raise HTTPException(
                403, f"The person confirms this proposal on its card in Web Chat, or on its page: {page}"
            )
        if (here.connection_id, here.location, here.thread) != (
            proposal.connection_id,
            proposal.location,
            proposal.thread,
        ):
            raise HTTPException(
                403, f"Confirm in the Slack conversation where Agent Barn posted the proposal, or on its page: {page}"
            )
        message = (
            self.slack_links.member_message(
                member.agent.id,
                here.connection_id,
                proposal.membership_id,
                here.location,
                member.message_id,
                here.thread,
            )
            if member.message_id
            else None
        )
        if message is None:
            raise HTTPException(
                403, f"Only the person's own reply in Slack can confirm; otherwise they confirm on its page: {page}"
            )
        if float(message.ts) <= float(proposal.slack_ts):
            raise HTTPException(403, f"Their reply came before the proposal; ask them to reply `{CONFIRM_WORD}`")
        if not confirms(message.text):
            raise HTTPException(
                403, f"Their reply does not say `{CONFIRM_WORD}`. Ask them to reply `{CONFIRM_WORD}`, or use: {page}"
            )
        return self._agent_read(self._carry_out(view, member.context, "slack"))

    # What the Member does on the web, signed in.

    def get(self, organization_id: UUID, proposal_id: UUID, context: CurrentUserContext) -> WorkflowProposalRead:
        return self._read(self._own_view(organization_id, proposal_id, context))

    def confirm(self, organization_id: UUID, proposal_id: UUID, context: CurrentUserContext) -> WorkflowProposalRead:
        view = self._own_view(organization_id, proposal_id, context)
        # Only the person, signed in: an Agent could be handed a Personal API key.
        if context.credential_class != CredentialClass.USER_SESSION:
            raise HTTPException(403, "Confirm a proposal signed in to Agent Barn, not with an API key")
        return self._read(self._carry_out(view, context, "web"))

    def cancel(self, organization_id: UUID, proposal_id: UUID, context: CurrentUserContext) -> WorkflowProposalRead:
        view = self._own_view(organization_id, proposal_id, context)
        if not self.repository.cancel(view.proposal.id, datetime.now(UTC)):
            raise HTTPException(409, self._not_pending(self._reread(view)))
        cancelled = self._reread(view)
        self._show_outcome_in_slack(cancelled, "You cancelled this proposal; nothing was done.")
        return self._read(cancelled)

    # Proposing.

    def _new(
        self,
        member: ChattingMember,
        kind: str,
        payload: dict[str, Any],
        client_request_id: UUID,
        workflow_id: UUID | None = None,
        version_id: UUID | None = None,
    ) -> WorkflowProposal:
        now = datetime.now(UTC)
        proposal = WorkflowProposal(
            created_at=now,
            updated_at=now,
            agent_id=member.agent.id,
            membership_id=member.context.require_current_user_organization().id,
            connection_id=member.origin.connection_id,
            location=member.origin.location,
            thread=member.origin.thread,
            kind=kind,
            client_request_id=client_request_id,
            request_hash="",
            payload=payload,
            workflow_id=workflow_id,
            version_id=version_id,
            expires_at=now + PROPOSAL_LIFETIME,
        )
        proposal.request_hash = _request_hash(proposal)
        return proposal

    def _propose(self, member: ChattingMember, proposal: WorkflowProposal) -> ProposalView:
        try:
            saved, created, replaced = self.repository.propose(proposal)
        except WorkflowConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        view = self.repository.view(saved.id)
        assert view is not None
        if not created:
            return view
        # Posted by Agent Barn itself, so the Member sees what they would confirm whoever made the
        # Agent propose it. A proposal that cannot be posted is withdrawn.
        try:
            posted = self._post(member.agent, member.origin, view)
        except Exception:
            logger.warning("Could not post workflow proposal %s", saved.id, exc_info=True)
            posted = False
        # A replaced proposal's post stops asking for a `confirm`, so no reply meant for it can
        # confirm the newer one.
        for replaced_id in replaced:
            if (replaced_view := self.repository.view(replaced_id)) is not None:
                self._show_outcome_in_slack(replaced_view, _REPLACED_OUTCOME)
        if not posted:
            self.repository.cancel(saved.id, datetime.now(UTC))
            raise HTTPException(
                503, "Agent Barn could not post the proposal in this conversation, so nothing was proposed. Try again."
            )
        return self._reread(view)

    def _post(self, agent: Agent, origin: ChatOrigin, view: ProposalView) -> bool:
        web = self.connections.get_active_by_platform_key(agent.id, WebPlatformPlugin.key)
        if web is not None and web.id == origin.connection_id:
            self.web_chat.post_agent_message(
                agent_id=agent.id,
                connection_id=web.id,
                channel_id=origin.location,
                thread_id=origin.thread,
                content=self._web_chat_text(view),
                message_key=f"workflow-proposal:{view.proposal.id}",
            )
            try:
                self.signals.publish(agent.id, CommunicationSignal(type=CommunicationSignalType.MESSAGE_CHANGED))
            except Exception:
                # The message is stored; an open chat shows it on its next refresh.
                logger.warning("Could not signal Web Chat about workflow proposal %s", view.proposal.id)
            return True
        slack = self.slack_links.member_conversation(
            agent.id, origin.connection_id, view.proposal.membership_id, origin.location
        )
        if slack is None:
            return False
        # In a channel the person is named, since the thread may hold others too.
        mention = "" if origin.location.startswith("D") else f"<@{slack.slack_user_id}> "
        text = mention + slack_text(
            f"{self._slack_text(view)}\n\nReply `{CONFIRM_WORD}` here to go ahead, or open the proposal to confirm "
            "or cancel it. Nothing happens until you confirm; it lapses in 30 minutes."
        )
        blocks = [
            {"type": "section", "text": {"type": "mrkdwn", "text": text}},
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Open proposal"},
                        "url": self._page_url(view),
                    }
                ],
            },
        ]
        ts = slack.client.post_message(origin.location, text, origin.thread, blocks)
        self.repository.record_slack_message(view.proposal.id, ts)
        return True

    def _web_chat_text(self, view: ProposalView) -> str:
        read = self._read(view)
        what = f"start a run of **{read.name}**" if read.kind == "start_run" else f"create the workflow **{read.name}**"
        return (
            f"I'd like to {what}. Nothing happens until you confirm it on the card below; "
            f"it lapses in 30 minutes.\n\n{self._page_url(view)}"
        )

    def _slack_text(self, view: ProposalView) -> str:
        read = self._read(view)
        lines: list[str]
        if read.kind == "start_run":
            title = f", titled “{read.title}”" if read.title and read.title != read.name else ""
            lines = [
                f"{read.agent_name} proposes to start a run of **{read.name}** (version {read.version_number}){title}."
            ]
            lines += [f"• {item.label}: {self._shown_value(item.value)}" for item in read.inputs] or ["No inputs."]
        else:
            assert read.draft is not None
            lines = [f"{read.agent_name} proposes to create the workflow **{read.name}**:"]
            lines += [
                f"{index}. {step.name}{' (Approval step)' if is_approval(step.model_dump()) else ''}: "
                f"{_short(step.goal, _SHOWN_INPUT_CHARS)}"
                for index, step in enumerate(read.draft.steps, start=1)
            ]
            if read.draft.inputs:
                lines.append(
                    "Inputs: "
                    + ", ".join(
                        f"{item.label} ({item.type}{'' if item.required else ', optional'})"
                        for item in read.draft.inputs
                    )
                )
        return "\n".join(lines)

    @staticmethod
    def _shown_value(value: Any) -> str:
        if isinstance(value, dict):
            return "a file"
        if isinstance(value, bool):
            return "yes" if value else "no"
        return _short(str(value), _SHOWN_INPUT_CHARS)

    # Confirming.

    def _carry_out(self, view: ProposalView, context: CurrentUserContext, confirmed_in: str) -> ProposalView:
        """Creates the workflow or starts the run with the Member's own authority, checked again now."""
        proposal = view.proposal
        if not self.repository.claim(proposal.id, confirmed_in, datetime.now(UTC)):
            current = self._reread(view)
            # Confirming twice does it once.
            if current.proposal.state == "CONFIRMED":
                return current
            raise HTTPException(409, self._not_pending(current))
        result: dict[str, UUID]
        try:
            if proposal.kind == "create_workflow":
                created = self.workflows.create(
                    view.organization_id,
                    WorkflowCreate(
                        draft=WorkflowDraft.model_validate(proposal.payload["draft"]),
                        default_agent_id=proposal.agent_id,
                    ),
                    context,
                )
                result = {"workflow_id": created.id}
            else:
                assert proposal.workflow_id is not None and proposal.version_id is not None
                run = self.runs.start(
                    WorkflowRunCreate(
                        workflow_id=proposal.workflow_id,
                        agent_id=proposal.agent_id,
                        version_id=proposal.version_id,
                        title=proposal.payload.get("title"),
                        client_request_id=proposal.client_request_id,
                        inputs=proposal.payload.get("inputs") or {},
                    ),
                    context,
                    chat_start=ChatStart(
                        connection_id=proposal.connection_id,
                        location=proposal.location,
                        thread=proposal.thread,
                        membership_id=proposal.membership_id,
                    ),
                )
                result = {"run_id": run.id}
        except Exception:
            # Nothing was done, so the Member can try again while the proposal lasts, unless a
            # newer proposal took its place meanwhile.
            if self.repository.release(proposal.id) == "REPLACED":
                self._show_outcome_in_slack(self._reread(view), _REPLACED_OUTCOME)
            raise
        try:
            self.repository.record_result(proposal.id, **result)
        except Exception:
            # It was done, so the proposal stays confirmed: confirming again must not do it twice.
            logger.exception("Workflow proposal %s was carried out, but its result was not recorded", proposal.id)
            raise
        confirmed = self._reread(view)
        self._show_outcome_in_slack(confirmed, f"Confirmed. {self._result_line(confirmed)}")
        return confirmed

    def _result_line(self, view: ProposalView) -> str:
        url = self._result_url(view)
        if view.proposal.kind == "create_workflow":
            return f"The workflow was created: {url}"
        return f"The run started: {url}"

    def _show_outcome_in_slack(self, view: ProposalView, outcome: str) -> None:
        """Replaces Agent Barn's Slack post of the proposal with what became of it."""
        proposal = view.proposal
        if proposal.slack_ts is None:
            return
        try:
            slack = self.slack_links.member_conversation(
                proposal.agent_id, proposal.connection_id, proposal.membership_id, proposal.location
            )
            if slack is not None:
                text = slack_text(f"{self._slack_text(view)}\n\n{outcome}")
                slack.client.update_message(proposal.location, proposal.slack_ts, text)
        except Exception:
            # The proposal itself is decided; only Slack's copy of it is stale.
            logger.warning("Could not update the Slack post of workflow proposal %s", proposal.id, exc_info=True)

    # Reading.

    def _members_view(self, member: ChattingMember, proposal_id: UUID) -> ProposalView:
        """One of this Agent's proposals for this Member; anyone else's is not found."""
        view = self.repository.view(proposal_id, member.agent.id)
        if view is None or view.proposal.membership_id != member.context.require_current_user_organization().id:
            raise HTTPException(404, "Proposal not found")
        return view

    def _own_view(self, organization_id: UUID, proposal_id: UUID, context: CurrentUserContext) -> ProposalView:
        """The signed-in Member's own proposal in this Organization; anyone else's is not found."""
        view = self.repository.view(proposal_id)
        membership = context.require_current_user_organization()
        if (
            view is None
            or view.organization_id != organization_id
            or membership.organization_id != organization_id
            or view.proposal.membership_id != membership.id
        ):
            raise HTTPException(404, "Proposal not found")
        return view

    def _reread(self, view: ProposalView) -> ProposalView:
        current = self.repository.view(view.proposal.id)
        if current is None:
            raise HTTPException(404, "Proposal not found")
        return current

    def _require_pending(self, view: ProposalView) -> None:
        if self._state(view.proposal) != "PENDING":
            raise HTTPException(409, self._not_pending(view))

    def _not_pending(self, view: ProposalView) -> str:
        return {
            "CONFIRMED": "This proposal was already confirmed",
            "CANCELLED": "This proposal was cancelled; propose it again if it is still wanted",
            "REPLACED": "A newer proposal in this conversation replaced this one",
            "LAPSED": "This proposal lapsed unconfirmed; propose it again if it is still wanted",
        }.get(self._state(view.proposal), "This proposal can no longer be confirmed")

    @staticmethod
    def _state(proposal: WorkflowProposal) -> str:
        if proposal.state == "PENDING" and proposal.expires_at <= datetime.now(UTC):
            return "LAPSED"
        return proposal.state

    def _read(self, view: ProposalView) -> WorkflowProposalRead:
        proposal = view.proposal
        draft: WorkflowDraft | None = None
        inputs: list[ProposalInputRead] = []
        if proposal.kind == "create_workflow":
            draft = WorkflowDraft.model_validate(proposal.payload["draft"])
            name = draft.name
        else:
            snapshot = view.snapshot or {}
            name = str(snapshot.get("name") or "Workflow")
            given = proposal.payload.get("inputs") or {}
            inputs = [
                ProposalInputRead(
                    key=item["key"], label=item["label"], type=item.get("type", "text"), value=given[item["key"]]
                )
                for item in snapshot.get("inputs") or []
                if item.get("key") in given
            ]
        return WorkflowProposalRead(
            id=proposal.id,
            kind=cast(ProposalKind, proposal.kind),
            state=cast(ProposalState, self._state(proposal)),
            agent_id=proposal.agent_id,
            agent_name=view.agent_name,
            created_at=proposal.created_at,
            expires_at=proposal.expires_at,
            decided_at=proposal.decided_at,
            confirmed_in=cast(ConfirmedIn | None, proposal.confirmed_in),
            workflow_id=proposal.workflow_id,
            version_id=proposal.version_id,
            version_number=view.version_number,
            name=name,
            title=proposal.payload.get("title"),
            inputs=inputs,
            draft=draft,
            run_id=proposal.run_id,
            page_path=proposal_page_path(view.organization_id, proposal.id),
        )

    def _agent_read(self, view: ProposalView) -> AgentWorkflowProposalRead:
        return AgentWorkflowProposalRead(
            **self._read(view).model_dump(), page_url=self._page_url(view), result_url=self._result_url(view)
        )

    def _page_url(self, view: ProposalView) -> str:
        return self.config.web_app_url.rstrip("/") + proposal_page_path(view.organization_id, view.proposal.id)

    def _result_url(self, view: ProposalView) -> str | None:
        base = f"{self.config.web_app_url.rstrip('/')}/dashboard/{view.organization_id}/workflows"
        if view.proposal.run_id is not None:
            return f"{base}?workflowRun={view.proposal.run_id}"
        if view.proposal.kind == "create_workflow" and view.proposal.workflow_id is not None:
            return f"{base}?workflow={view.proposal.workflow_id}"
        return None
