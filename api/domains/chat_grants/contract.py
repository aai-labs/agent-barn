"""The chatting Member an Agent acts for.

An Agent's own key never carries a person's authority. A chat grant, minted for one inbound
message from a known Member, lets that message's turn act for that Member; every use rechecks
the Member's current Membership and Permissions through the services it calls.
"""

from dataclasses import dataclass
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from fastapi_injector import Injected

from api.domains.agents.models import Agent
from api.domains.auth.models import CurrentUserContext
from api.domains.ingest.service import authenticated_agent

CHAT_GRANT_HEADER = "X-Agentbarn-Chat-Grant"


@dataclass(frozen=True)
class ChatOrigin:
    """Where the message came from, so replies about its work can go back there."""

    connection_id: UUID
    location: str
    thread: str | None


@dataclass(frozen=True)
class ChattingMember:
    agent: Agent
    # The Member's own context in the Agent's Organization, built from current state.
    context: CurrentUserContext
    origin: ChatOrigin
    # The message the grant rests on: a Web Chat delivery id, or a Slack message's timestamp.
    message_id: str | None = None


class ChatGrantRejected(Exception):
    """The grant is missing, expired, for another Agent, or its Member no longer qualifies."""


class ChatGrantVerifier(Protocol):
    def verify(self, agent: Agent, grant: str) -> ChattingMember: ...


def chatting_member(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    verifier: Annotated[ChatGrantVerifier, Injected(ChatGrantVerifier)],
    grant: Annotated[str | None, Header(alias=CHAT_GRANT_HEADER)] = None,
) -> ChattingMember:
    """The Member whose chat message this Agent is acting on; 403 when there is none."""
    if not grant:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only a message from a known Member can do this; this conversation has none",
        )
    try:
        return verifier.verify(agent, grant)
    except ChatGrantRejected as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(error)) from None
