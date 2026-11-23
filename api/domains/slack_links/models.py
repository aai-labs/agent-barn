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
    # The Member sent a code from Agent Barn to an Agent's Slack bot.
    CODE = "CODE"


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
        sa.CheckConstraint("method IN ('EMAIL','CODE')", name="ck_slack_link_method"),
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


class SlackLinkCode(BaseModel, table=True):
    """A one-time, short-lived code a Member sends to an Agent's Slack bot to link their Slack user.

    Only the code's SHA-256 hash is stored.
    """

    __tablename__: str = "slack_link_code"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["membership_id", "organization_id"],
            ["user_organization.id", "user_organization.organization_id"],
            name="fk_slack_link_code_membership_organization",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("code_hash", name="uq_slack_link_code_hash"),
        sa.Index("ix_slack_link_code_membership", "membership_id"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    membership_id: UUID = SqlField(nullable=False)
    code_hash: str = SqlField(nullable=False, max_length=64)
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


class SlackLinkCodeRead(DTO):
    # Shown once; send it to any of the Organization's Agents in Slack within the expiry.
    code: str
    expires_at: datetime


class SlackLinkCodeMessage(DTO):
    """A message the Agent's Slack bot received that holds a link code, named so Agent Barn can read it."""

    model_config = ConfigDict(extra="forbid")
    channel_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9]+$")
    message_ts: str = Field(min_length=1, max_length=32, pattern=r"^\d+\.\d+$")
    thread_ts: str | None = Field(default=None, max_length=32, pattern=r"^\d+\.\d+$")


class SlackLinkResult(DTO):
    linked: bool
    # What to tell the person in Slack.
    message: str
