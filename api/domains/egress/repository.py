from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4, uuid7

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent, AgentStatus
from api.domains.egress.models import (
    AgentEgressDestination,
    AgentEgressToken,
    EgressOutcome,
    EgressRoute,
    NetworkAccessMode,
    OrganizationEgressSettings,
)
from api.domains.events import ActorIdentity, EventDelivery, SubjectIdentity, SubjectIdentityType
from api.domains.events.catalog import EVENT_REGISTRY, ORGANIZATION_NETWORK_ACCESS_CHANGED
from api.domains.events.repository import OutboxMessageRepository
from api.domains.integrations.models import AgentIntegrationRuntime
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

LIVE_RUNTIME_STATES = ("preparing", "provisioned", "ready", "stopping")


@dataclass(frozen=True)
class AgentToRestart:
    id: UUID
    name: str


@dataclass(frozen=True)
class DestinationSummary:
    agent_id: UUID
    agent_name: str
    host: str
    provider: str | None
    route: EgressRoute
    outcome: EgressOutcome
    connections: int
    first_seen_at: datetime
    last_seen_at: datetime


@inject
@singleton
@dataclass
class EgressRepository:
    delegate: PostgresRepositoryDelegate
    outbox_repository: OutboxMessageRepository

    def mode(self, organization_id: UUID) -> NetworkAccessMode:
        with Session(self.delegate.engine) as session:
            return _mode(session, organization_id)

    def set_mode_with_event(
        self,
        organization_id: UUID,
        mode: NetworkAccessMode,
        *,
        actor: ActorIdentity,
        actor_display: str,
        subject_display: str,
    ) -> list[UUID]:
        """Returns the Event's deliveries to enqueue, none when the mode was already set."""
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            session.exec(
                insert(OrganizationEgressSettings)
                .values(
                    id=uuid7(),
                    created_at=now,
                    updated_at=now,
                    organization_id=organization_id,
                    mode=NetworkAccessMode.OFF.value,
                )
                .on_conflict_do_nothing(constraint="uq_organization_egress_settings_organization")
            )
            settings = session.exec(
                select(OrganizationEgressSettings)
                .where(OrganizationEgressSettings.organization_id == organization_id)
                .with_for_update()
            ).one()
            previous = NetworkAccessMode(settings.mode)
            if previous == mode:
                return []
            settings.mode = mode.value
            session.add(settings)
            event = EVENT_REGISTRY.build_event(
                event_name=ORGANIZATION_NETWORK_ACCESS_CHANGED,
                schema_version=1,
                occurred_at=now,
                organization_id=organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.ORGANIZATION, id=organization_id, organization_id=organization_id
                ),
                correlation_id=uuid4(),
                payload={
                    "organization_id": organization_id,
                    "mode": mode.value,
                    "previous_mode": previous.value,
                    "actor_display": actor_display,
                    "subject_display": subject_display,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return delivery_ids

    def set_token(
        self, agent_id: UUID, organization_id: UUID, token_hash: str, generation: UUID, mode: NetworkAccessMode
    ) -> None:
        """Replaces the Agent's token with the one for `generation`."""
        now = datetime.now(UTC)
        statement = insert(AgentEgressToken).values(
            id=uuid7(),
            created_at=now,
            updated_at=now,
            organization_id=organization_id,
            agent_id=agent_id,
            token_hash=token_hash,
            generation=generation,
            mode=mode.value,
        )
        with Session(self.delegate.engine) as session:
            session.exec(
                statement.on_conflict_do_update(
                    constraint="uq_agent_egress_token_agent",
                    set_={
                        "organization_id": organization_id,
                        "token_hash": token_hash,
                        "generation": generation,
                        "mode": mode.value,
                        "updated_at": now,
                    },
                )
            )
            session.commit()

    def authorize_token(self, token_hash: str) -> AgentEgressToken | None:
        """The token's row, only while its generation is the Agent's current one and has not stopped or failed.

        An Agent that is still starting is accepted, because its runtime connects before its status is Running.
        """
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(AgentEgressToken)
                .join(
                    Agent,
                    (col(Agent.id) == col(AgentEgressToken.agent_id))
                    & (col(Agent.organization_id) == col(AgentEgressToken.organization_id)),
                )
                .join(AgentIntegrationRuntime, col(AgentIntegrationRuntime.agent_id) == col(Agent.id))
                .where(
                    AgentEgressToken.token_hash == token_hash,
                    col(AgentEgressToken.generation) == col(AgentIntegrationRuntime.generation),
                    col(AgentIntegrationRuntime.state).in_(LIVE_RUNTIME_STATES),
                    col(Agent.deleted_at).is_(None),
                )
            ).first()

    def started_mode(self, agent_id: UUID) -> NetworkAccessMode:
        """The mode the Agent's current pod started in. A Bot runs in its parent's pod."""
        with Session(self.delegate.engine) as session:
            mode = session.exec(
                select(AgentEgressToken.mode)
                .join(
                    Agent,
                    col(AgentEgressToken.agent_id) == sa.func.coalesce(col(Agent.parent_agent_id), col(Agent.id)),
                )
                .join(
                    AgentIntegrationRuntime,
                    (col(AgentIntegrationRuntime.agent_id) == col(AgentEgressToken.agent_id))
                    & (col(AgentIntegrationRuntime.generation) == col(AgentEgressToken.generation)),
                )
                .where(Agent.id == agent_id)
            ).first()
        return NetworkAccessMode(mode) if mode else NetworkAccessMode.OFF

    def agents_to_restart(self, organization_id: UUID) -> list[AgentToRestart]:
        """Running Agents whose pod started in another mode than the Organization's. Bots follow their Parent."""
        with Session(self.delegate.engine) as session:
            started_mode = sa.func.coalesce(col(AgentEgressToken.mode), NetworkAccessMode.OFF.value)
            rows = session.exec(
                select(Agent.id, Agent.name)
                .outerjoin(AgentIntegrationRuntime, col(AgentIntegrationRuntime.agent_id) == col(Agent.id))
                .outerjoin(
                    AgentEgressToken,
                    (col(AgentEgressToken.agent_id) == col(Agent.id))
                    & (col(AgentEgressToken.generation) == col(AgentIntegrationRuntime.generation)),
                )
                .where(
                    Agent.organization_id == organization_id,
                    Agent.status == AgentStatus.RUNNING,
                    col(Agent.parent_agent_id).is_(None),
                    col(Agent.deleted_at).is_(None),
                    started_mode != _mode(session, organization_id).value,
                )
                .order_by(col(Agent.name), col(Agent.id))
            ).all()
        return [AgentToRestart(id=agent_id, name=name) for agent_id, name in rows]

    def record_destination(
        self,
        agent_id: UUID,
        organization_id: UUID,
        host: str,
        *,
        route: EgressRoute,
        outcome: EgressOutcome,
        at: datetime,
        provider: str | None = None,
    ) -> None:
        """Counts one connection in the hour it happened."""
        now = datetime.now(UTC)
        statement = insert(AgentEgressDestination).values(
            id=uuid7(),
            created_at=now,
            updated_at=now,
            organization_id=organization_id,
            agent_id=agent_id,
            host=host.lower().rstrip("."),
            provider=provider,
            route=route.value,
            outcome=outcome.value,
            hour=at.astimezone(UTC).replace(minute=0, second=0, microsecond=0),
            connections=1,
            first_seen_at=at,
            last_seen_at=at,
        )
        with Session(self.delegate.engine) as session:
            session.exec(
                statement.on_conflict_do_update(
                    constraint="uq_agent_egress_destination_agent_hour",
                    set_={
                        "connections": col(AgentEgressDestination.connections) + 1,
                        "first_seen_at": sa.func.least(
                            col(AgentEgressDestination.first_seen_at), statement.excluded.first_seen_at
                        ),
                        "last_seen_at": sa.func.greatest(
                            col(AgentEgressDestination.last_seen_at), statement.excluded.last_seen_at
                        ),
                        "updated_at": now,
                    },
                )
            )
            session.commit()

    def destinations(self, organization_id: UUID, *, since: datetime, limit: int) -> list[DestinationSummary]:
        """Where the Organization's live Agents connected since `since`, most recent first."""
        last_seen = sa.func.max(col(AgentEgressDestination.last_seen_at))
        identity = (
            col(AgentEgressDestination.agent_id),
            col(Agent.name),
            col(AgentEgressDestination.host),
            col(AgentEgressDestination.provider),
            col(AgentEgressDestination.route),
            col(AgentEgressDestination.outcome),
        )
        statement = (
            sa.select(
                *identity,
                sa.func.sum(col(AgentEgressDestination.connections)),
                sa.func.min(col(AgentEgressDestination.first_seen_at)),
                last_seen,
            )
            .join(Agent, col(Agent.id) == col(AgentEgressDestination.agent_id))
            .where(
                col(AgentEgressDestination.organization_id) == organization_id,
                col(AgentEgressDestination.last_seen_at) >= since,
                col(Agent.deleted_at).is_(None),
            )
            .group_by(*identity)
            .order_by(last_seen.desc(), col(AgentEgressDestination.host), col(AgentEgressDestination.agent_id))
            .limit(limit)
        )
        with self.delegate.engine.connect() as connection:
            rows = connection.execute(statement).all()
        return [
            DestinationSummary(
                agent_id=agent_id,
                agent_name=agent_name,
                host=host,
                provider=provider,
                route=EgressRoute(route),
                outcome=EgressOutcome(outcome),
                connections=int(connections),
                first_seen_at=first_seen_at,
                last_seen_at=last_seen_at,
            )
            for (
                agent_id,
                agent_name,
                host,
                provider,
                route,
                outcome,
                connections,
                first_seen_at,
                last_seen_at,
            ) in rows
        ]


def _mode(session: Session, organization_id: UUID) -> NetworkAccessMode:
    mode = session.exec(
        select(OrganizationEgressSettings.mode).where(OrganizationEgressSettings.organization_id == organization_id)
    ).first()
    return NetworkAccessMode(mode) if mode else NetworkAccessMode.OFF
