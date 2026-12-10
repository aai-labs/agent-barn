from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from injector import inject, singleton
from sqlmodel import Session, col, select

from api.domains.agent_settings.models import (
    DEFAULT_AGENT_LLM_BUDGET_SETTING,
    DEFAULT_MODEL_SETTING,
    IDLE_AUTOSTOP_DAYS_SETTING,
    IDLE_AUTOSTOP_ENABLED_SETTING,
    VOLUME_ALERTS_ENABLED_SETTING,
    OrganizationAgentSettings,
)
from api.domains.events import ActorIdentity, EventDelivery, SubjectIdentity, SubjectIdentityType
from api.domains.events.catalog import EVENT_REGISTRY, ORGANIZATION_AGENT_SETTINGS_CHANGED
from api.domains.events.repository import OutboxMessageRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@dataclass(frozen=True)
class AgentSettingsChangeResult:
    settings: OrganizationAgentSettings
    delivery_ids: list[UUID]


@inject
@singleton
@dataclass
class AgentSettingsRepository:
    delegate: PostgresRepositoryDelegate
    outbox_repository: OutboxMessageRepository

    def get_for_org(self, organization_id: UUID) -> OrganizationAgentSettings | None:
        with Session(self.delegate.engine) as session:
            query = select(OrganizationAgentSettings).where(
                col(OrganizationAgentSettings.organization_id) == organization_id
            )
            return session.exec(query).first()

    def set_default_model_with_event(
        self,
        organization_id: UUID,
        default_model: str | None,
        *,
        previous: str | None,
        inheriting_agent_count: int,
        actor: ActorIdentity,
        actor_display: str,
        subject_display: str,
        correlation_id: UUID | None = None,
        in_transaction: Callable[[Session], None] | None = None,
    ) -> AgentSettingsChangeResult:
        """Persists the default model and stages its change Event atomically, after
        `in_transaction`, which may raise to refuse the write."""
        return self._set_with_event(
            organization_id,
            DEFAULT_MODEL_SETTING,
            default_model,
            previous=previous,
            inheriting_agent_count=inheriting_agent_count,
            actor=actor,
            actor_display=actor_display,
            subject_display=subject_display,
            correlation_id=correlation_id,
            in_transaction=in_transaction,
        )

    def set_default_agent_llm_budget_with_event(
        self,
        organization_id: UUID,
        amount_usd: float | None,
        *,
        previous: float | None,
        inheriting_agent_count: int,
        actor: ActorIdentity,
        actor_display: str,
        subject_display: str,
        reason: str | None = None,
    ) -> AgentSettingsChangeResult:
        """Persists the default Agent spend limit and stages its change Event atomically."""
        return self._set_with_event(
            organization_id,
            DEFAULT_AGENT_LLM_BUDGET_SETTING,
            amount_usd,
            previous=previous,
            inheriting_agent_count=inheriting_agent_count,
            actor=actor,
            actor_display=actor_display,
            subject_display=subject_display,
            reason=reason,
        )

    def set_idle_autostop_with_event(
        self,
        organization_id: UUID,
        setting: str,
        value: bool | int | None,
        *,
        previous: bool | int | None,
        agent_count: int,
        actor: ActorIdentity,
        actor_display: str,
        subject_display: str,
    ) -> AgentSettingsChangeResult:
        """Persists one idle autostop setting and stages its change Event atomically.
        `agent_count` is every Agent of the Organization, since the policy reaches them all."""
        if setting not in (IDLE_AUTOSTOP_ENABLED_SETTING, IDLE_AUTOSTOP_DAYS_SETTING):
            raise ValueError(f"Not an idle autostop setting: {setting}")
        return self._set_with_event(
            organization_id,
            setting,
            value,
            previous=previous,
            inheriting_agent_count=agent_count,
            actor=actor,
            actor_display=actor_display,
            subject_display=subject_display,
        )

    def set_volume_alerts_with_event(
        self,
        organization_id: UUID,
        value: bool | None,
        *,
        previous: bool | None,
        agent_count: int,
        actor: ActorIdentity,
        actor_display: str,
        subject_display: str,
    ) -> AgentSettingsChangeResult:
        """Persists whether storage emails go out, and stages its change Event atomically.
        `agent_count` is every Agent of the Organization, since the emails cover them all."""
        return self._set_with_event(
            organization_id,
            VOLUME_ALERTS_ENABLED_SETTING,
            value,
            previous=previous,
            inheriting_agent_count=agent_count,
            actor=actor,
            actor_display=actor_display,
            subject_display=subject_display,
        )

    def _set_with_event(
        self,
        organization_id: UUID,
        setting: str,
        value: bool | str | float | None,
        *,
        previous: bool | str | float | None,
        inheriting_agent_count: int,
        actor: ActorIdentity,
        actor_display: str,
        subject_display: str,
        reason: str | None = None,
        correlation_id: UUID | None = None,
        in_transaction: Callable[[Session], None] | None = None,
    ) -> AgentSettingsChangeResult:
        """One setting column and its change Event, atomically.

        The settings row, the Outbox Message and its Event Deliveries share one
        session and one commit, so a settings change can never be visible without
        its audit record. The row is created here on first write; callers read a
        missing row as "follows the platform default". `in_transaction` runs first in
        that session, so whatever it reads or locks holds until the commit; if it
        raises, nothing is written.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            if in_transaction is not None:
                in_transaction(session)
            settings = session.exec(
                select(OrganizationAgentSettings).where(
                    col(OrganizationAgentSettings.organization_id) == organization_id
                )
            ).first()
            if settings is None:
                settings = OrganizationAgentSettings(organization_id=organization_id)
            setattr(settings, setting, value)
            settings.updated_at = datetime.now(UTC)
            session.add(settings)
            session.flush()

            event = EVENT_REGISTRY.build_event(
                event_name=ORGANIZATION_AGENT_SETTINGS_CHANGED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.ORGANIZATION,
                    id=organization_id,
                    organization_id=organization_id,
                ),
                correlation_id=correlation_id or uuid4(),
                payload={
                    "organization_id": organization_id,
                    "setting": setting,
                    "previous": previous,
                    "current": value,
                    "inheriting_agent_count": inheriting_agent_count,
                    "reason": reason,
                    "actor_display": actor_display,
                    "subject_display": subject_display,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            session.refresh(settings)
            return AgentSettingsChangeResult(settings=settings, delivery_ids=delivery_ids)
