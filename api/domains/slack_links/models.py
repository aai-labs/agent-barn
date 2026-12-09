"""Slack Links: which Member of an Organization a Slack user is, in one Slack workspace."""

import enum
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as DTO
from pydantic import ConfigDict, Field
from sqlmodel import Field as SqlField

from api.infrastructure.postgres.models import BaseModel


class SlackLinkMethod(str, enum.Enum):
    # The Slack user's workspace email matched the Member's verified email.
    EMAIL = "EMAIL"
    # The Slack user asked with `/agentbarn link`, and the Member opened the link Agent Barn sent them.
    COMMAND = "COMMAND"


class SlackLink(BaseModel, table=True):
    """A Slack user, in one workspace, known as one Member of an Organization.

    One link covers every Agent of the Organization whose Slack app is in that workspace. A
    Slack user holds at most one active link per Organization and workspace, and so does a
    Member; linking again ends the earlier one. Removing the Membership removes its links.
    """

    __tablename__: str = "slack_link"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["membership_id", "organization_id"],
            ["user_organization.id", "user_organization.organization_id"],
            name="fk_slack_link_membership_organization",
            ondelete="CASCADE",
        ),
        sa.Index(
            "uq_slack_link_active_slack_user",
            "organization_id",
            "slack_team_id",
            "slack_user_id",
            unique=True,
            postgresql_where=sa.text("unlinked_at IS NULL"),
        ),
        sa.Index(
            "uq_slack_link_active_membership",
            "organization_id",
            "slack_team_id",
            "membership_id",
            unique=True,
            postgresql_where=sa.text("unlinked_at IS NULL"),
        ),
        sa.CheckConstraint("method IN ('EMAIL','COMMAND')", name="ck_slack_link_method"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    membership_id: UUID = SqlField(nullable=False)
    slack_team_id: str = SqlField(nullable=False, max_length=64)
    slack_team_name: str | None = SqlField(default=None, nullable=True, max_length=255)
    slack_user_id: str = SqlField(nullable=False, max_length=64)
    slack_user_name: str | None = SqlField(default=None, nullable=True, max_length=255)
    method: str = SqlField(nullable=False, max_length=16)
    unlinked_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )


class SlackLinkRequest(BaseModel, table=True):
    """A Slack user's `/agentbarn link`: the one-time, short-lived link Agent Barn sent them in Slack.

    The Slack user is the one Agent Barn sent the link to, in their direct messages with the
    Agent's app; whichever Member opens it while signed in is linked to them. Only the link's
    SHA-256 hash is stored.
    """

    __tablename__: str = "slack_link_request"
    __table_args__ = (
        sa.UniqueConstraint("token_hash", name="uq_slack_link_request_token_hash"),
        sa.Index("ix_slack_link_request_slack_user", "organization_id", "slack_team_id", "slack_user_id"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    slack_team_id: str = SqlField(nullable=False, max_length=64)
    slack_team_name: str | None = SqlField(default=None, nullable=True, max_length=255)
    slack_user_id: str = SqlField(nullable=False, max_length=64)
    slack_user_name: str | None = SqlField(default=None, nullable=True, max_length=255)
    token_hash: str = SqlField(nullable=False, max_length=64)
    expires_at: datetime = SqlField(nullable=False, sa_type=sa.DateTime(timezone=True))  # type: ignore
    consumed_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    link_id: UUID | None = SqlField(default=None, nullable=True, foreign_key="slack_link.id", ondelete="SET NULL")


class SlackLinkRead(DTO):
    id: UUID
    slack_team_id: str
    slack_team_name: str | None
    slack_user_id: str
    slack_user_name: str | None
    method: SlackLinkMethod
    created_at: datetime


class SlackLinkCommand(DTO):
    """Who typed `/agentbarn link` to the Agent's Slack app; Agent Barn sends the link to that Slack user only."""

    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=64, pattern=r"^[UW][A-Z0-9]+$")


class SlackLinkAsk(DTO):
    """A person who asked the Agent in Slack to link their account, and the conversation they asked in.

    The runtime names both; Agent Barn sends the link only when Slack shows that person wrote last there.
    """

    model_config = ConfigDict(extra="forbid")
    # Some runtimes lowercase Slack's ids; Slack's own are uppercase.
    channel_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9]+$")
    user_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9]+$")
    thread_ts: str | None = Field(default=None, max_length=32, pattern=r"^\d+\.\d+$")


class SlackCommandReply(DTO):
    # What to tell the person in Slack, only them.
    message: str


class SlackLinkToken(DTO):
    """The secret part of the link Agent Barn sent in Slack, sent in the body to keep it out of URLs and logs."""

    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=20, max_length=128)


class SlackLinkRequestRead(DTO):
    """The Slack user a link would make the signed-in Member, to show before they confirm."""

    slack_team_id: str
    slack_team_name: str | None
    slack_user_id: str
    slack_user_name: str | None
    expires_at: datetime
