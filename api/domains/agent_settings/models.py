from datetime import datetime
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field
from sqlmodel import Field as SqlField
from sqlmodel import SQLModel

from api.infrastructure.postgres.models import BaseModel

# Idle autostop window bounds, in whole days because the sweep runs once a day: a window
# shorter than a day could not be kept. 90 days is past any idle period worth paying a pod for.
IDLE_AUTOSTOP_MIN_DAYS = 1
IDLE_AUTOSTOP_MAX_DAYS = 90


class OrganizationAgentSettings(BaseModel, table=True):
    """Organization-scoped defaults applied to the Agents in that Organization.

    One row per Organization, created lazily on first write. Every setting column is
    nullable and NULL means "follow the platform value", so an Organization that has
    never opened Agent Settings needs no row at all. Further settings (default
    approval mode, runtime, platform, tool policy, budgets) are added here as more
    typed nullable columns rather than as a JSON blob, so each keeps its own
    validation and its own change Event.
    """

    __tablename__: str = "organization_agent_settings"

    __table_args__ = (
        sa.UniqueConstraint("organization_id", name="uq_organization_agent_settings_organization_id"),
        sa.CheckConstraint(
            "default_agent_llm_budget_usd IS NULL OR default_agent_llm_budget_usd >= 0",
            name="check_default_agent_llm_budget_non_negative",
        ),
        sa.CheckConstraint(
            f"idle_autostop_days IS NULL OR idle_autostop_days BETWEEN {IDLE_AUTOSTOP_MIN_DAYS} "
            f"AND {IDLE_AUTOSTOP_MAX_DAYS}",
            name="check_idle_autostop_days_range",
        ),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    # Tracks the platform default model while NULL rather than snapshotting it, so an
    # Organization that never picks a default follows platform model upgrades.
    default_model: str | None = SqlField(default=None, nullable=True)
    # Spend limit (USD) for Agents that set none of their own. NULL follows
    # AGENT_DEFAULT_LLM_BUDGET_USD. Tracked live, not snapshotted: changing it moves
    # every inheriting Agent's limit.
    default_agent_llm_budget_usd: float | None = SqlField(default=None, nullable=True)
    # Idle autostop. NULL follows the platform's (PlatformIdleAutostopSettings), read at
    # every sweep, so a platform change moves every Organization that has not chosen. While
    # the platform has it on, `idle_autostop_enabled` is ignored and `idle_autostop_days` is
    # held to the platform's window.
    idle_autostop_enabled: bool | None = SqlField(default=None, nullable=True)
    idle_autostop_days: int | None = SqlField(default=None, nullable=True)
    # Whether Owners and Admins are emailed when an Agent's storage is close to full
    # (AF-543). NULL is on: the emails are on until an Organization turns them off.
    volume_alerts_enabled: bool | None = SqlField(default=None, nullable=True)


class PlatformAgentSettings(SQLModel, table=True):
    __tablename__: str = "platform_agent_settings"
    __table_args__ = (sa.CheckConstraint("id = 1", name="ck_platform_agent_settings_singleton"),)
    id: int = SqlField(default=1, primary_key=True)
    model: str
    updated_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    updated_by: UUID | None = SqlField(default=None, foreign_key="user.id", ondelete="SET NULL")


class PlatformIdleAutostopSettings(SQLModel, table=True):
    """Idle autostop for the platform, set by Platform Administrators. No row follows
    AGENT_IDLE_AUTOSTOP_ENABLED / AGENT_IDLE_AUTOSTOP_DAYS."""

    __tablename__: str = "platform_idle_autostop_settings"
    __table_args__ = (
        sa.CheckConstraint("id = 1", name="ck_platform_idle_autostop_settings_singleton"),
        sa.CheckConstraint(
            f"max_idle_days BETWEEN {IDLE_AUTOSTOP_MIN_DAYS} AND {IDLE_AUTOSTOP_MAX_DAYS}",
            name="ck_platform_idle_autostop_settings_max_idle_days_range",
        ),
    )
    id: int = SqlField(default=1, primary_key=True)
    enabled: bool
    max_idle_days: int
    updated_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    updated_by: UUID | None = SqlField(default=None, foreign_key="user.id", ondelete="SET NULL")


class PlatformIdleAutostopRead(PydanticBaseModel):
    # On: every Organization's Agents are stopped after at most `max_idle_days` unused, and
    # an Organization may only choose a shorter window. Off: an Organization may turn it on.
    enabled: bool
    # The ceiling while on, and the window of an Organization that has not chosen one.
    max_idle_days: int
    updated_at: datetime | None = None


class PlatformIdleAutostopUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    max_idle_days: int = Field(ge=IDLE_AUTOSTOP_MIN_DAYS, le=IDLE_AUTOSTOP_MAX_DAYS)


class PlatformDefaultModelRead(PydanticBaseModel):
    model: str
    updated_at: datetime | None = None


DefaultModelSource = Literal["organization", "platform"]

DEFAULT_MODEL_SETTING = "default_model"
DEFAULT_AGENT_LLM_BUDGET_SETTING = "default_agent_llm_budget_usd"
IDLE_AUTOSTOP_ENABLED_SETTING = "idle_autostop_enabled"
IDLE_AUTOSTOP_DAYS_SETTING = "idle_autostop_days"
VOLUME_ALERTS_ENABLED_SETTING = "volume_alerts_enabled"


class AgentSettingsRead(PydanticBaseModel):
    # The Organization's own choice; None means it follows the platform default.
    default_model: str | None
    # What the default resolves to right now.
    effective_default_model: str
    default_model_source: DefaultModelSource
    # Agents following the default, and Agents pinning their own model. Counted
    # across the whole Organization: these numbers describe the blast radius of a
    # policy change rather than a list the caller may read.
    inheriting_agent_count: int
    override_agent_count: int
    # The Organization's own default Agent spend limit; None follows the platform's.
    default_agent_llm_budget_usd: float | None = None
    # What an Agent without a limit of its own is held to right now.
    effective_default_agent_llm_budget_usd: float
    # Agents following the default limit, and Agents with a limit of their own.
    budget_inheriting_agent_count: int
    budget_override_agent_count: int
    # Whether the caller may change the default Agent spend limit.
    can_manage_llm_budget: bool = False
    # Idle autostop: the Organization's own choices (None follows the platform), and what
    # the sweep applies right now.
    idle_autostop_enabled: bool | None = None
    idle_autostop_days: int | None = None
    effective_idle_autostop_enabled: bool
    effective_idle_autostop_days: int
    # The platform's: while on, the Organization cannot turn autostop off or choose a
    # window longer than `platform_idle_autostop_days`.
    platform_idle_autostop_enabled: bool
    platform_idle_autostop_days: int
    # Storage emails: the Organization's own choice (None is on), and whether they go out.
    volume_alerts_enabled: bool | None = None
    effective_volume_alerts_enabled: bool = True
    updated_at: datetime | None


class AgentSettingsUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    # An explicit null reverts to following the platform default. Omitting the field
    # leaves the stored value untouched, which is what keeps this DTO usable once
    # further settings are added alongside it.
    default_model: str | None = None
    # Same semantics: an explicit null follows the platform default, omitted leaves it.
    default_agent_llm_budget_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    # Idle autostop, same semantics: an explicit null follows the platform, omitted leaves it.
    idle_autostop_enabled: bool | None = None
    idle_autostop_days: int | None = Field(default=None, ge=IDLE_AUTOSTOP_MIN_DAYS, le=IDLE_AUTOSTOP_MAX_DAYS)
    # Storage emails, same semantics: an explicit null turns them back on, omitted leaves it.
    volume_alerts_enabled: bool | None = None


class IdleAutostopPolicy(PydanticBaseModel):
    """What the idle autostop sweep applies to one Organization's Agents."""

    model_config = ConfigDict(frozen=True)

    enabled: bool
    idle_days: int
