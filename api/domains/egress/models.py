from datetime import datetime
from enum import StrEnum
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict
from sqlmodel import Field as SqlField

from api.infrastructure.postgres.models import BaseModel


class NetworkAccessMode(StrEnum):
    OFF = "OFF"
    WATCH = "WATCH"


class EgressRoute(StrEnum):
    PROXY = "PROXY"
    GATEWAY = "GATEWAY"


class EgressOutcome(StrEnum):
    ALLOWED = "ALLOWED"
    REFUSED = "REFUSED"


def _agent_in_organization(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["agent_id", "organization_id"],
        ["agent.id", "agent.organization_id"],
        name=f"fk_{table}_agent_organization",
        ondelete="CASCADE",
    )


def _check_in(column: str, values: type[StrEnum]) -> str:
    allowed = ", ".join(f"'{value.value}'" for value in values)
    return f"{column} IN ({allowed})"


class OrganizationEgressSettings(BaseModel, table=True):
    """The Organization's network access mode. No row means Off."""

    __tablename__: str = "organization_egress_settings"
    __table_args__ = (
        sa.UniqueConstraint("organization_id", name="uq_organization_egress_settings_organization"),
        sa.CheckConstraint(_check_in("mode", NetworkAccessMode), name="ck_organization_egress_settings_mode"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    mode: str = SqlField(nullable=False, max_length=16)


class AgentEgressToken(BaseModel, table=True):
    """The credential one Agent generation presents to the egress proxy, and the mode it started with."""

    __tablename__: str = "agent_egress_token"
    __table_args__ = (
        _agent_in_organization("agent_egress_token"),
        sa.UniqueConstraint("agent_id", name="uq_agent_egress_token_agent"),
        sa.UniqueConstraint("token_hash", name="uq_agent_egress_token_hash"),
        sa.CheckConstraint(_check_in("mode", NetworkAccessMode), name="ck_agent_egress_token_mode"),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(nullable=False)
    token_hash: str = SqlField(nullable=False, max_length=64)
    generation: UUID = SqlField(nullable=False)
    mode: str = SqlField(nullable=False, max_length=16)


class AgentEgressDestination(BaseModel, table=True):
    """How often an Agent connected to one host in one hour. Never paths, queries, headers or content."""

    __tablename__: str = "agent_egress_destination"
    __table_args__ = (
        _agent_in_organization("agent_egress_destination"),
        sa.UniqueConstraint(
            "agent_id",
            "hour",
            "host",
            "provider",
            "route",
            "outcome",
            name="uq_agent_egress_destination_agent_hour",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(_check_in("route", EgressRoute), name="ck_agent_egress_destination_route"),
        sa.CheckConstraint(_check_in("outcome", EgressOutcome), name="ck_agent_egress_destination_outcome"),
        sa.CheckConstraint("connections > 0", name="ck_agent_egress_destination_connections_positive"),
        sa.Index("ix_agent_egress_destination_organization_hour", "organization_id", "hour"),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(nullable=False)
    host: str = SqlField(nullable=False, max_length=253)
    provider: str | None = SqlField(default=None, nullable=True, max_length=50)
    route: str = SqlField(nullable=False, max_length=16)
    outcome: str = SqlField(nullable=False, max_length=16)
    hour: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    connections: int = SqlField(sa_column=sa.Column(sa.BigInteger(), nullable=False))
    first_seen_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    last_seen_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))


class AgentToRestartRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str


class NetworkAccessRead(PydanticBaseModel):
    mode: NetworkAccessMode
    can_manage: bool
    # Running Agents that started in another mode.
    agents_to_restart: list[AgentToRestartRead]


class NetworkAccessUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: NetworkAccessMode


class DestinationRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    agent_id: UUID
    agent_name: str
    host: str
    provider: str | None
    route: EgressRoute
    outcome: EgressOutcome
    connections: int
    first_seen_at: datetime
    last_seen_at: datetime


class DestinationsRead(PydanticBaseModel):
    since: datetime
    # Whether older destinations were left out because there are too many to list.
    truncated: bool
    items: list[DestinationRead]
