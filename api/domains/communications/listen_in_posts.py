"""Whether a listening Agent may post, or has to look first at what other Agents posted.

Each Agent listening in on a room runs its own turn, so several would answer one question the
same way. Just before posting, an Agent's runtime asks here. The post is recorded and allowed
when no other Agent has posted in the conversation since the message being answered arrived;
otherwise the runtime gets those posts to show the Agent.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field

from api.core.metrics import LISTEN_IN_POSTS
from api.domains.agents.models import Agent
from api.domains.communications.listen_in_post_repository import ListenInPostRepository
from api.domains.communications.models import CommunicationPlatform, ListenInPost, ListenInPostRead
from api.domains.communications.repository import CommunicationConnectionRepository

# How long posts are kept, so also the oldest message a check can cover.
LISTEN_IN_POST_RETENTION = timedelta(hours=6)
_ROOM_SETTINGS = {
    CommunicationPlatform.SLACK: "listen_in_channel_ids",
    CommunicationPlatform.DISCORD: "listen_in_channel_ids",
    CommunicationPlatform.TELEGRAM: "listen_in_chat_ids",
}


class ListenInPostCreate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: Literal[CommunicationPlatform.SLACK, CommunicationPlatform.DISCORD, CommunicationPlatform.TELEGRAM]
    room_id: str = Field(min_length=1, max_length=255)
    # The thread or topic inside the room; empty when the room has none.
    conversation_id: str = Field(default="", max_length=255)
    # How long ago the message being answered arrived; an age, because the Agent's clock may differ from ours.
    age_seconds: float = Field(ge=0, le=LISTEN_IN_POST_RETENTION.total_seconds())
    # Empty for a message without text, such as an image.
    question: str = Field(default="", max_length=2000)
    text: str = Field(min_length=1, max_length=8000)
    # Other Agents' posts this turn has already been shown; after them, only answers to `question` count.
    seen_ids: list[UUID] = Field(default_factory=list, max_length=50)
    # This turn was refused before.
    retry: bool = False
    # The runtime refuses the post itself and only wants what other Agents posted.
    check_only: bool = False


class ListenInPostDecisionRead(PydanticBaseModel):
    allowed: bool
    # The recorded post, to release if sending it fails.
    post_id: UUID | None
    # What other Agents posted, oldest first.
    posts: list[ListenInPostRead]


@inject
@singleton
@dataclass
class ListenInPostService:
    connections: CommunicationConnectionRepository
    posts: ListenInPostRepository

    def request(self, agent: Agent, data: ListenInPostCreate) -> ListenInPostDecisionRead:
        if not self._listens_in(agent, data):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Listen-in channel not found")
        post_id, posts = self.posts.record_unless_answered(
            ListenInPost(
                organization_id=agent.organization_id,
                agent_id=agent.id,
                platform_key=data.platform.value,
                room_id=data.room_id,
                conversation_id=data.conversation_id,
                question=data.question,
                text=data.text,
            ),
            cutoff=datetime.now(UTC) - timedelta(seconds=data.age_seconds),
            seen_ids=data.seen_ids,
            check_only=data.check_only,
        )
        allowed = post_id is not None
        LISTEN_IN_POSTS.labels(outcome=_outcome(allowed, data.retry)).inc()
        return ListenInPostDecisionRead(allowed=allowed, post_id=post_id, posts=posts)

    def release(self, agent: Agent, post_id: UUID) -> None:
        if not self.posts.release(post_id, agent.id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    def _listens_in(self, agent: Agent, data: ListenInPostCreate) -> bool:
        connection = self.connections.get_active_by_platform_key(agent.id, data.platform.value)
        if connection is None or not connection.enabled:
            return False
        rooms = {str(room) for room in connection.settings.get(_ROOM_SETTINGS[data.platform]) or []}
        # A Discord thread can be a Listen-in channel itself, without its parent channel.
        return data.room_id in rooms or (
            data.platform is CommunicationPlatform.DISCORD and data.conversation_id in rooms
        )


def _outcome(allowed: bool, retry: bool) -> str:
    if allowed:
        return "posted_after_refusal" if retry else "posted"
    return "refused_again" if retry else "refused"
