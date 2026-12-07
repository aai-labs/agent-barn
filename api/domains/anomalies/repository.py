from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, col, select

from api.domains.anomalies.detection import Verdict
from api.domains.anomalies.exceptions import AnomalyAlreadyReviewed, AnomalyNotFound
from api.domains.anomalies.models import (
    ActivityKind,
    AgentActivitySeen,
    AgentAnomaly,
    AgentAnomalyOverride,
    AgentAnomalyState,
    AnomalyAlertEmailReceipt,
    AnomalySignal,
    ClassificationState,
    OrganizationAnomalySettings,
    PlatformAnomalySettings,
    PlatformAnomalySettingsRead,
    ResolutionOutcome,
    ReviewCursor,
    ReviewStatus,
    SeenKind,
    SeverityLevel,
)
from api.domains.events import (
    ActorIdentity,
    ActorIdentityType,
    EventDelivery,
    SubjectIdentity,
    SubjectIdentityType,
)
from api.domains.events.catalog import (
    AGENT_ANOMALY_ACKNOWLEDGED,
    AGENT_ANOMALY_FLAGGED,
    AGENT_ANOMALY_OVERRIDE_CHANGED,
    AGENT_ANOMALY_RESOLVED,
    EVENT_REGISTRY,
    ORGANIZATION_ANOMALY_ALERTS_CHANGED,
    ORGANIZATION_ANOMALY_DETECTION_CHANGED,
    PLATFORM_ANOMALY_DETECTION_CHANGED,
)
from api.domains.events.repository import OutboxMessageRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.shared.models import Pagination


@dataclass(frozen=True)
class OverrideValues:
    sensitivity: str
    max_llm_tokens_per_hour: int | None
    max_llm_calls_per_hour: int | None


_REVIEW_STATUS_CONDITIONS = {
    ReviewStatus.NEW: sa.and_(col(AgentAnomaly.acknowledged_at).is_(None), col(AgentAnomaly.resolved_at).is_(None)),
    ReviewStatus.ACKNOWLEDGED: sa.and_(
        col(AgentAnomaly.acknowledged_at).is_not(None), col(AgentAnomaly.resolved_at).is_(None)
    ),
    ReviewStatus.RESOLVED: col(AgentAnomaly.resolved_at).is_not(None),
}


def _severity_conditions(level: SeverityLevel) -> list:
    """Classified, with a score that rounds to `level` (as `severity_level` rounds it)."""
    index = list(SeverityLevel).index(level)
    conditions = [
        col(AgentAnomaly.classification_state) == ClassificationState.CLASSIFIED.value,
        col(AgentAnomaly.classification_severity).is_not(None),
    ]
    if index > 0:
        conditions.append(col(AgentAnomaly.classification_severity) >= index - 0.5)
    if index < len(SeverityLevel) - 1:
        conditions.append(col(AgentAnomaly.classification_severity) < index + 0.5)
    return conditions


@dataclass(frozen=True)
class Review:
    """Who reviewed flagged activity, by user id, and what they noted."""

    user_id: UUID
    note: str | None


@dataclass(frozen=True)
class Actor:
    identity: ActorIdentity
    display: str


def _locked_settings(session: Session, organization_id: UUID, *, read: bool = False) -> OrganizationAnomalySettings:
    """The Organization's settings row, locked until the transaction ends. An Organization
    that never chose has none, so one is written first with the defaults (detection and
    alerts on): turning detection off and a check recording then always meet on a row."""
    now = datetime.now(UTC)
    session.exec(
        pg_insert(OrganizationAnomalySettings)  # type: ignore[call-overload]
        .values(
            id=uuid4(),
            created_at=now,
            updated_at=now,
            organization_id=organization_id,
            enabled=True,
            alerts_enabled=True,
        )
        .on_conflict_do_nothing(constraint="uq_organization_anomaly_settings_organization_id")
    )
    return session.exec(
        select(OrganizationAnomalySettings)
        .where(col(OrganizationAnomalySettings.organization_id) == organization_id)
        .with_for_update(read=read)
    ).one()


@inject
@singleton
@dataclass
class PlatformAnomalyRepository:
    """Whether anomaly detection is on for the platform, written with its audit Event."""

    delegate: PostgresRepositoryDelegate
    outbox_repository: OutboxMessageRepository

    def read(self) -> PlatformAnomalySettingsRead:
        with Session(self.delegate.engine) as session:
            row = session.get(PlatformAnomalySettings, 1)
            return PlatformAnomalySettingsRead(
                enabled=row is not None and row.enabled, updated_at=row.updated_at if row else None
            )

    def set_enabled(
        self, enabled: bool, actor_id: UUID, actor_display: str
    ) -> tuple[PlatformAnomalySettingsRead, list[UUID]]:
        """Persist the switch and its audit Event; saving the current value records nothing."""
        with Session(self.delegate.engine) as session:
            # Serializes changes, including creation of the singleton row.
            session.connection().execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": "platform-anomaly-settings"},
            )
            row = session.get(PlatformAnomalySettings, 1)
            previous = row is not None and row.enabled
            if previous == enabled:
                return PlatformAnomalySettingsRead(enabled=enabled, updated_at=row.updated_at if row else None), []
            now = datetime.now(UTC)
            session.merge(PlatformAnomalySettings(id=1, enabled=enabled, updated_at=now, updated_by=actor_id))
            event = EVENT_REGISTRY.build_event(
                event_name=PLATFORM_ANOMALY_DETECTION_CHANGED,
                schema_version=1,
                occurred_at=now,
                organization_id=None,
                actor=ActorIdentity(type=ActorIdentityType.USER, id=actor_id),
                subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id="platform-anomaly-detection"),
                correlation_id=uuid4(),
                payload={
                    "enabled": enabled,
                    "previous_enabled": previous,
                    "actor_display": actor_display,
                    "subject_display": "Unusual activity",
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return PlatformAnomalySettingsRead(enabled=enabled, updated_at=now), delivery_ids


@inject
@singleton
@dataclass
class AnomalySettingsRepository:
    """The Organization opt-in and per-Agent overrides, each written with its audit Event."""

    delegate: PostgresRepositoryDelegate
    outbox_repository: OutboxMessageRepository

    def get_settings(self, organization_id: UUID) -> OrganizationAnomalySettings | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(OrganizationAnomalySettings).where(
                    col(OrganizationAnomalySettings.organization_id) == organization_id
                )
            ).first()

    def update_settings_with_events(
        self,
        organization_id: UUID,
        *,
        enabled: bool | None,
        alerts_enabled: bool | None,
        actor: Actor,
        subject_display: str,
    ) -> list[UUID]:
        """Detection, alerts or both, with a change Event for each that moved, in one
        transaction. A setting left out (None) or unchanged writes nothing."""
        with Session(self.delegate.engine) as session:
            settings = _locked_settings(session, organization_id)
            previous_enabled, previous_alerts = settings.enabled, settings.alerts_enabled
            detection_moves = enabled is not None and enabled != previous_enabled
            alerts_move = alerts_enabled is not None and alerts_enabled != previous_alerts
            if not detection_moves and not alerts_move:
                return []
            subject = SubjectIdentity(
                type=SubjectIdentityType.ORGANIZATION, id=organization_id, organization_id=organization_id
            )
            delivery_ids: list[UUID] = []
            if detection_moves:
                assert enabled is not None
                self._set_detection(session, settings, enabled)
                delivery_ids += self._stage(
                    session,
                    ORGANIZATION_ANOMALY_DETECTION_CHANGED,
                    organization_id=organization_id,
                    actor=actor,
                    subject=subject,
                    payload={
                        "organization_id": organization_id,
                        "enabled": enabled,
                        "previous_enabled": previous_enabled,
                        "actor_display": actor.display,
                        "subject_display": subject_display,
                    },
                )
            if alerts_move:
                # `updated_at` is the detection version a running check compares before it
                # records (`check_writes`), so it stays as it is: changing who is emailed
                # must not throw away what a check found.
                session.exec(
                    sa.update(OrganizationAnomalySettings)  # type: ignore[call-overload]
                    .where(col(OrganizationAnomalySettings.id) == settings.id)
                    .values(alerts_enabled=alerts_enabled, updated_at=OrganizationAnomalySettings.updated_at)
                )
                delivery_ids += self._stage(
                    session,
                    ORGANIZATION_ANOMALY_ALERTS_CHANGED,
                    organization_id=organization_id,
                    actor=actor,
                    subject=subject,
                    payload={
                        "organization_id": organization_id,
                        "alerts_enabled": alerts_enabled,
                        "previous_alerts_enabled": previous_alerts,
                        "actor_display": actor.display,
                        "subject_display": subject_display,
                    },
                )
            session.commit()
            return delivery_ids

    @staticmethod
    def _set_detection(session: Session, settings: OrganizationAnomalySettings, enabled: bool) -> None:
        now = datetime.now(UTC)
        settings.enabled = enabled
        settings.updated_at = now
        session.add(settings)
        if not enabled:
            # Nothing watches an ongoing Anomaly once detection is off, so it ends
            # now; a deviation still going when it is back on starts a new one.
            session.exec(
                sa.update(AgentAnomaly)  # type: ignore[call-overload]
                .where(
                    col(AgentAnomaly.organization_id) == settings.organization_id,
                    col(AgentAnomaly.ended_at).is_(None),
                )
                .values(ended_at=now, updated_at=now)
            )
            # The check stops reading while detection is off. Forgetting how far it
            # got makes it learn the gap when turned back on, rather than flag
            # everything the Agents did meanwhile as a first use.
            session.exec(
                sa.delete(AgentAnomalyState).where(  # type: ignore[call-overload]
                    col(AgentAnomalyState.organization_id) == settings.organization_id
                )
            )
        session.flush()

    def acknowledge_with_event(
        self, agent_id: UUID, anomaly_id: UUID, review: Review, *, actor: Actor, subject_display: str
    ) -> tuple[AgentAnomaly, list[UUID]]:
        """Acknowledge an Agent's Anomaly and stage its audit Event, atomically. Refused once
        it is acknowledged or resolved, so a review is never overwritten."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            anomaly = self._locked_anomaly(session, agent_id, anomaly_id)
            if anomaly.resolved_at is not None:
                raise AnomalyAlreadyReviewed("This activity is already resolved.")
            if anomaly.acknowledged_at is not None:
                raise AnomalyAlreadyReviewed("This activity is already acknowledged.")
            anomaly.acknowledged_at = datetime.now(UTC)
            anomaly.acknowledged_by_user_id = review.user_id
            anomaly.acknowledged_by_display = actor.display
            anomaly.acknowledgement_note = review.note
            delivery_ids = self._stage_review(
                session, AGENT_ANOMALY_ACKNOWLEDGED, anomaly, review, actor=actor, subject_display=subject_display
            )
            session.commit()
            return anomaly, delivery_ids

    def resolve_with_event(
        self,
        agent_id: UUID,
        anomaly_id: UUID,
        review: Review,
        outcome: ResolutionOutcome,
        *,
        actor: Actor,
        subject_display: str,
    ) -> tuple[AgentAnomaly, list[UUID]]:
        """Resolve an Agent's Anomaly and stage its audit Event, atomically. Refused once it
        is resolved; it need not have been acknowledged first."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            anomaly = self._locked_anomaly(session, agent_id, anomaly_id)
            if anomaly.resolved_at is not None:
                raise AnomalyAlreadyReviewed("This activity is already resolved.")
            anomaly.resolved_at = datetime.now(UTC)
            anomaly.resolved_by_user_id = review.user_id
            anomaly.resolved_by_display = actor.display
            anomaly.resolution_outcome = outcome.value
            anomaly.resolution_note = review.note
            delivery_ids = self._stage_review(
                session,
                AGENT_ANOMALY_RESOLVED,
                anomaly,
                review,
                actor=actor,
                subject_display=subject_display,
                outcome=outcome.value,
            )
            session.commit()
            return anomaly, delivery_ids

    @staticmethod
    def _locked_anomaly(session: Session, agent_id: UUID, anomaly_id: UUID) -> AgentAnomaly:
        anomaly = session.exec(
            select(AgentAnomaly)
            .where(col(AgentAnomaly.id) == anomaly_id, col(AgentAnomaly.agent_id) == agent_id)
            .with_for_update()
        ).first()
        if anomaly is None:
            raise AnomalyNotFound()
        return anomaly

    def _stage_review(
        self,
        session: Session,
        event_name: str,
        anomaly: AgentAnomaly,
        review: Review,
        *,
        actor: Actor,
        subject_display: str,
        **extra: str,
    ) -> list[UUID]:
        session.add(anomaly)
        session.flush()
        return self._stage(
            session,
            event_name,
            organization_id=anomaly.organization_id,
            actor=actor,
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT, id=anomaly.agent_id, organization_id=anomaly.organization_id
            ),
            payload={
                "organization_id": anomaly.organization_id,
                "agent_id": anomaly.agent_id,
                "anomaly_id": anomaly.id,
                "signal": anomaly.signal,
                "note": review.note,
                "actor_display": actor.display,
                "subject_display": subject_display,
                **extra,
            },
        )

    def get_override(self, agent_id: UUID) -> AgentAnomalyOverride | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(AgentAnomalyOverride).where(col(AgentAnomalyOverride.agent_id) == agent_id)
            ).first()

    def set_override_with_event(
        self,
        organization_id: UUID,
        agent_id: UUID,
        values: OverrideValues,
        *,
        actor: Actor,
        subject_display: str,
    ) -> tuple[AgentAnomalyOverride, list[UUID]]:
        """An Agent's override and its change Event, atomically. No Event when nothing changed."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            override = session.exec(
                select(AgentAnomalyOverride).where(col(AgentAnomalyOverride.agent_id) == agent_id).with_for_update()
            ).first()
            if override is None:
                override = AgentAnomalyOverride(organization_id=organization_id, agent_id=agent_id)
            previous = OverrideValues(
                sensitivity=override.sensitivity,
                max_llm_tokens_per_hour=override.max_llm_tokens_per_hour,
                max_llm_calls_per_hour=override.max_llm_calls_per_hour,
            )
            if previous == values:
                return override, []
            override.sensitivity = values.sensitivity
            override.max_llm_tokens_per_hour = values.max_llm_tokens_per_hour
            override.max_llm_calls_per_hour = values.max_llm_calls_per_hour
            override.updated_at = datetime.now(UTC)
            session.add(override)
            session.flush()
            delivery_ids = self._stage(
                session,
                AGENT_ANOMALY_OVERRIDE_CHANGED,
                organization_id=organization_id,
                actor=actor,
                subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id),
                payload={
                    "organization_id": organization_id,
                    "agent_id": agent_id,
                    "sensitivity": values.sensitivity,
                    "previous_sensitivity": previous.sensitivity,
                    "max_llm_usage_per_hour": values.max_llm_tokens_per_hour,
                    "previous_max_llm_usage_per_hour": previous.max_llm_tokens_per_hour,
                    "max_llm_calls_per_hour": values.max_llm_calls_per_hour,
                    "previous_max_llm_calls_per_hour": previous.max_llm_calls_per_hour,
                    "actor_display": actor.display,
                    "subject_display": subject_display,
                },
            )
            session.commit()
            return override, delivery_ids

    def _stage(
        self,
        session: Session,
        event_name: str,
        *,
        organization_id: UUID,
        actor: Actor,
        subject: SubjectIdentity,
        payload: dict,
    ) -> list[UUID]:
        event = EVENT_REGISTRY.build_event(
            event_name=event_name,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=actor.identity,
            subject=subject,
            correlation_id=uuid4(),
            payload=payload,
        )
        self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
        return list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))


@dataclass(frozen=True)
class SeenUse:
    """One tool, integration, action or host an Agent used, and when."""

    kind: SeenKind
    subject: str
    first_at: datetime
    last_at: datetime


@inject
@singleton
@dataclass
class AnomalyRepository:
    """What the scheduled check reads and records.

    Unscoped: the check is background work with no caller, and no router reaches the
    writes. It takes each Organization and Agent from persisted rows, never from input.
    """

    delegate: PostgresRepositoryDelegate
    outbox_repository: OutboxMessageRepository

    def turned_off_organization_ids(self) -> set[UUID]:
        """The Organizations that turned detection off for themselves."""
        with Session(self.delegate.engine) as session:
            query = select(col(OrganizationAnomalySettings.organization_id)).where(
                col(OrganizationAnomalySettings.enabled).is_(False)
            )
            return set(session.exec(query).all())

    def stop_except(self, organization_ids: Collection[UUID]) -> None:
        """Stop detection for every Organization but those still checked, as an Organization
        turning it off does (`_set_detection`): ongoing Anomalies end, and how far each
        Agent was read is forgotten so the gap is learned rather than flagged when checks
        resume. Run by every scheduled check, so it does nothing once they are stopped."""
        watched = list(organization_ids)
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(AgentAnomaly)  # type: ignore[call-overload]
                .where(col(AgentAnomaly.organization_id).not_in(watched), col(AgentAnomaly.ended_at).is_(None))
                .values(ended_at=now, updated_at=now)
            )
            session.exec(
                sa.delete(AgentAnomalyState).where(  # type: ignore[call-overload]
                    col(AgentAnomalyState.organization_id).not_in(watched)
                )
            )
            session.commit()

    def detection_version(self, organization_id: UUID) -> datetime | None:
        """When the Organization's detection setting last changed, while it is on;
        None while it is off. A check records what it found only if this has not
        changed since it started (`check_writes`)."""
        with Session(self.delegate.engine) as session:
            settings = _locked_settings(session, organization_id, read=True)
            version = settings.updated_at if settings.enabled else None
            session.commit()
        return version

    def expected_risky_activity(self, agent_id: UUID, *, since: datetime, limit: int) -> list[AgentAnomaly]:
        """The Agent's risky activity an Owner or Admin resolved as expected since `since`,
        most recently resolved first, at most `limit`."""
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(AgentAnomaly)
                    .where(
                        col(AgentAnomaly.agent_id) == agent_id,
                        col(AgentAnomaly.signal) == AnomalySignal.RISKY_ACTIVITY.value,
                        col(AgentAnomaly.resolution_outcome) == ResolutionOutcome.EXPECTED.value,
                        col(AgentAnomaly.resolved_at) >= since,
                    )
                    .order_by(col(AgentAnomaly.resolved_at).desc())
                    .limit(limit)
                ).all()
            )

    def detection_turned_back_on_at(self, organization_id: UUID) -> datetime | None:
        """When the Organization last turned detection back on; None while it is off, and
        when it never turned it off, since it is on by default. Its row is written once with
        one time for `created_at` and `updated_at` (`_locked_settings`), and after that only
        turning detection off or on moves `updated_at`."""
        with Session(self.delegate.engine) as session:
            settings = session.exec(
                select(OrganizationAnomalySettings).where(
                    col(OrganizationAnomalySettings.organization_id) == organization_id
                )
            ).first()
        if settings is None or not settings.enabled or settings.updated_at == settings.created_at:
            return None
        return settings.updated_at

    @contextmanager
    def checking(self, agent_id: UUID) -> Iterator[bool]:
        """Whether this is the only check of the Agent under way, held until the block
        ends. A session lock on its own connection, so it lasts through classifying,
        which runs outside any transaction, and goes with the connection if the process
        dies, so a check that died never holds up the next."""
        key = {"key": f"anomaly-check:{agent_id}"}
        with self.delegate.engine.connect() as connection:
            held = bool(connection.execute(_TRY_LOCK, key).scalar_one())
            try:
                yield held
            finally:
                if held:
                    connection.execute(_UNLOCK, key)

    @contextmanager
    def check_writes(self, organization_id: UUID, agent_id: UUID, version: datetime) -> Iterator[CheckWrites | None]:
        """One transaction for everything a check of one Agent records, or None when
        detection was turned off (or off and on again) since the check started.

        The Organization's settings row stays share-locked until the transaction ends.
        Turning detection off locks it for update, so the two never interleave: a check
        cannot reopen what turning off ended, or bring back the progress it forgot.
        """
        with Session(self.delegate.engine) as session:
            settings = _locked_settings(session, organization_id, read=True)
            if not settings.enabled or settings.updated_at != version:
                yield None
                return
            yield CheckWrites(session, organization_id, agent_id, uuid4(), self.outbox_repository)
            session.commit()

    def get_state(self, agent_id: UUID) -> AgentAnomalyState | None:
        with Session(self.delegate.engine) as session:
            return session.exec(select(AgentAnomalyState).where(col(AgentAnomalyState.agent_id) == agent_id)).first()

    def last_seen(self, agent_id: UUID, kind: SeenKind, subjects: Collection[str]) -> dict[str, datetime]:
        if not subjects:
            return {}
        with Session(self.delegate.engine) as session:
            query = select(col(AgentActivitySeen.subject), col(AgentActivitySeen.last_seen_at)).where(
                col(AgentActivitySeen.agent_id) == agent_id,
                col(AgentActivitySeen.kind) == kind.value,
                col(AgentActivitySeen.subject).in_(list(subjects)),
            )
            return dict(session.exec(query).all())  # type: ignore[arg-type]

    def list_anomalies(self, agent_id: UUID, pagination: Pagination) -> tuple[list[AgentAnomaly], int]:
        """One Agent's Anomalies, most recently started first. The caller has already
        authorized the Agent."""
        with Session(self.delegate.engine) as session:
            total = session.exec(
                select(sa.func.count()).select_from(AgentAnomaly).where(col(AgentAnomaly.agent_id) == agent_id)
            ).one()
            items = session.exec(
                select(AgentAnomaly)
                .where(col(AgentAnomaly.agent_id) == agent_id)
                .order_by(col(AgentAnomaly.started_at).desc(), col(AgentAnomaly.id).desc())
                .offset((pagination.page - 1) * pagination.size)
                .limit(pagination.size)
            ).all()
            return list(items), int(total)

    def list_organization_anomalies(
        self,
        organization_id: UUID,
        agent_ids: Collection[UUID],
        statuses: Collection[ReviewStatus],
        severity: SeverityLevel | None,
        pagination: Pagination,
    ) -> tuple[list[AgentAnomaly], int]:
        """The Anomalies of the given Agents of an Organization, most recently started
        first, narrowed by review status (any of them; all when empty) and severity. The
        caller has already authorized the Organization and chosen the Agents."""
        conditions = [
            col(AgentAnomaly.organization_id) == organization_id,
            col(AgentAnomaly.agent_id).in_(list(agent_ids)),
        ]
        if statuses:
            conditions.append(sa.or_(*[_REVIEW_STATUS_CONDITIONS[status] for status in statuses]))
        if severity is not None:
            conditions += _severity_conditions(severity)
        with Session(self.delegate.engine) as session:
            total = session.exec(select(sa.func.count()).select_from(AgentAnomaly).where(*conditions)).one()
            items = session.exec(
                select(AgentAnomaly)
                .where(*conditions)
                .order_by(col(AgentAnomaly.started_at).desc(), col(AgentAnomaly.id).desc())
                .offset((pagination.page - 1) * pagination.size)
                .limit(pagination.size)
            ).all()
            return list(items), int(total)

    def seen_since(self, agent_id: UUID, since: datetime) -> list[AgentActivitySeen]:
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentActivitySeen)
                .where(col(AgentActivitySeen.agent_id) == agent_id, col(AgentActivitySeen.last_seen_at) >= since)
                .order_by(col(AgentActivitySeen.kind), col(AgentActivitySeen.subject))
            )
            return list(session.exec(query).all())

    def end_ongoing_except(self, organization_id: UUID, agent_ids: Collection[UUID], at: datetime) -> None:
        """End the ongoing Anomalies of an Organization's Agents other than `agent_ids`
        (the ones still checked), such as Agents deleted since the last check."""
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(AgentAnomaly)  # type: ignore[call-overload]
                .where(
                    col(AgentAnomaly.organization_id) == organization_id,
                    col(AgentAnomaly.agent_id).not_in(list(agent_ids)),
                    col(AgentAnomaly.ended_at).is_(None),
                )
                .values(ended_at=at, updated_at=datetime.now(UTC))
            )
            session.commit()

    def unresolved_anomalies(self, agent_id: UUID) -> list[AgentAnomaly]:
        """An Agent's Anomalies no Owner or Admin has resolved yet."""
        with Session(self.delegate.engine) as session:
            query = select(AgentAnomaly).where(
                col(AgentAnomaly.agent_id) == agent_id, col(AgentAnomaly.resolved_at).is_(None)
            )
            return list(session.exec(query).all())

    def get_anomalies(self, anomaly_ids: Collection[UUID]) -> list[AgentAnomaly]:
        """The given Anomalies, oldest first."""
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentAnomaly)
                .where(col(AgentAnomaly.id).in_(list(anomaly_ids)))
                .order_by(col(AgentAnomaly.started_at), col(AgentAnomaly.id))
            )
            return list(session.exec(query).all())

    def anomalies_of_check(self, check_id: UUID) -> list[AgentAnomaly]:
        """The Anomalies one check started, oldest first."""
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentAnomaly)
                .where(col(AgentAnomaly.check_id) == check_id)
                .order_by(col(AgentAnomaly.started_at), col(AgentAnomaly.id))
            )
            return list(session.exec(query).all())

    def ongoing_signals(self, agent_id: UUID, *, excluding: Collection[UUID]) -> list[AnomalySignal]:
        """The signals of an Agent's ongoing Anomalies other than `excluding`, each once."""
        with Session(self.delegate.engine) as session:
            signals = session.exec(
                select(AgentAnomaly.signal)
                .where(
                    col(AgentAnomaly.agent_id) == agent_id,
                    col(AgentAnomaly.ended_at).is_(None),
                    col(AgentAnomaly.id).not_in(list(excluding)),
                )
                .distinct()
                .order_by(col(AgentAnomaly.signal))
            ).all()
            return [AnomalySignal(signal) for signal in signals]

    def find_notified_alert_recipients(self, delivery_id: UUID) -> set[str]:
        with Session(self.delegate.engine) as session:
            return set(
                session.exec(
                    select(AnomalyAlertEmailReceipt.recipient_email).where(
                        col(AnomalyAlertEmailReceipt.delivery_id) == delivery_id
                    )
                ).all()
            )

    def record_alert_recipient_notified(self, delivery_id: UUID, recipient_email: str) -> None:
        with Session(self.delegate.engine) as session:
            session.add(AnomalyAlertEmailReceipt(delivery_id=delivery_id, recipient_email=recipient_email))
            try:
                session.commit()
            except IntegrityError:
                # The receipt already exists, which is exactly the idempotency it records.
                session.rollback()

    def set_classification(self, anomaly_id: UUID, category: str, severity: float, details: dict[str, Any]) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(AgentAnomaly)  # type: ignore[call-overload]
                .where(col(AgentAnomaly.id) == anomaly_id)
                .values(
                    classification_state=ClassificationState.CLASSIFIED.value,
                    classification_category=category,
                    classification_severity=severity,
                    classification=details,
                    updated_at=datetime.now(UTC),
                )
            )
            session.commit()

    def mark_classification_attempted(self, anomaly_ids: Collection[UUID]) -> None:
        """The check has finished trying to classify these, whatever came of it."""
        if not anomaly_ids:
            return
        self._mark_classification_attempted(col(AgentAnomaly.id).in_(list(anomaly_ids)))

    def give_up_classifying(self, agent_id: UUID) -> None:
        """Mark as tried whatever of the Agent's a check never finished classifying,
        because it died part way. Only while `checking` the Agent: no other check of it
        is under way then, so none is still being classified."""
        self._mark_classification_attempted(col(AgentAnomaly.agent_id) == agent_id)

    def _mark_classification_attempted(self, which: Any) -> None:
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(AgentAnomaly)  # type: ignore[call-overload]
                .where(which, col(AgentAnomaly.classification_attempted_at).is_(None))
                .values(classification_attempted_at=now, updated_at=now)
            )
            session.commit()


_TRY_LOCK = sa.text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))")
_UNLOCK = sa.text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))")


@dataclass
class CheckWrites:
    """What one check of one Agent records. Nothing is committed until the check has
    recorded everything (`AnomalyRepository.check_writes`), so a check that fails part
    way leaves no trace and its retry records each Anomaly once."""

    session: Session
    organization_id: UUID
    agent_id: UUID
    # Stamped on every Anomaly this check starts.
    check_id: UUID
    outbox_repository: OutboxMessageRepository

    def record_flagged(self) -> list[UUID]:
        """The alert Event for the Anomalies this check started, recorded with them so a
        crash after the commit cannot lose it. It names the check rather than each
        Anomaly, so its size does not grow with how much the check found.

        Returns its delivery ids, which the check
        enqueues once it has classified them; until then the deliveries wait, and
        reconciliation sends them if the check never gets that far."""
        event = EVENT_REGISTRY.build_event(
            event_name=AGENT_ANOMALY_FLAGGED,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=self.organization_id,
            actor=ActorIdentity(type=ActorIdentityType.SYSTEM, id="anomaly-checks"),
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT, id=self.agent_id, organization_id=self.organization_id
            ),
            correlation_id=uuid4(),
            payload={"organization_id": self.organization_id, "agent_id": self.agent_id, "check_id": self.check_id},
        )
        self.outbox_repository.stage(session=self.session, registry=EVENT_REGISTRY, event=event)
        return self.outbox_repository.delivery_ids_for_event(self.session, event.event_id)

    def open_or_update(self, signal: AnomalySignal, verdict: Verdict, at: datetime) -> UUID | None:
        """Start an Anomaly for `signal`, or bring the ongoing one up to date. Returns
        the new Anomaly's id when one started, None when an ongoing one was updated.

        The observed value keeps the highest seen, so the record shows how far the
        deviation went; the usual value and threshold follow the latest check.
        """
        ongoing = self.session.exec(
            select(AgentAnomaly)
            .where(
                col(AgentAnomaly.agent_id) == self.agent_id,
                col(AgentAnomaly.signal) == signal.value,
                col(AgentAnomaly.subject).is_(None),
                col(AgentAnomaly.ended_at).is_(None),
            )
            .with_for_update()
        ).first()
        started = ongoing is None
        if ongoing is None:
            ongoing = AgentAnomaly(
                organization_id=self.organization_id,
                agent_id=self.agent_id,
                signal=signal.value,
                observed_value=verdict.observed,
                check_id=self.check_id,
                started_at=at,
                last_observed_at=at,
            )
        ongoing.observed_value = max(ongoing.observed_value, verdict.observed)
        ongoing.usual_value = verdict.usual
        ongoing.threshold = verdict.threshold
        ongoing.last_observed_at = at
        ongoing.updated_at = datetime.now(UTC)
        self.session.add(ongoing)
        self.session.flush()
        return ongoing.id if started else None

    def end_ongoing(self, signal: AnomalySignal, at: datetime) -> None:
        self.session.exec(
            sa.update(AgentAnomaly)  # type: ignore[call-overload]
            .where(
                col(AgentAnomaly.agent_id) == self.agent_id,
                col(AgentAnomaly.signal) == signal.value,
                col(AgentAnomaly.ended_at).is_(None),
            )
            .values(ended_at=at, updated_at=datetime.now(UTC))
        )

    def record_first_use(self, signal: AnomalySignal, subject: str, at: datetime, uses: int) -> UUID:
        """A first use is a moment, not a stretch of time: it starts and ends at once."""
        anomaly = AgentAnomaly(
            organization_id=self.organization_id,
            agent_id=self.agent_id,
            signal=signal.value,
            subject=subject,
            observed_value=uses,
            check_id=self.check_id,
            started_at=at,
            last_observed_at=at,
            ended_at=at,
        )
        self.session.add(anomaly)
        self.session.flush()
        return anomaly.id

    def mark_seen(self, uses: list[SeenUse]) -> None:
        """Record uses (one per kind and subject), keeping the earliest first use and
        the latest last use."""
        if not uses:
            return
        now = datetime.now(UTC)
        statement = pg_insert(AgentActivitySeen).values(
            [
                {
                    "id": uuid4(),
                    "created_at": now,
                    "updated_at": now,
                    "organization_id": self.organization_id,
                    "agent_id": self.agent_id,
                    "kind": use.kind.value,
                    "subject": use.subject,
                    "first_seen_at": use.first_at,
                    "last_seen_at": use.last_at,
                }
                for use in uses
            ]
        )
        table = SQLModel.metadata.tables[AgentActivitySeen.__tablename__]
        statement = statement.on_conflict_do_update(
            constraint="uq_agent_activity_seen_agent_kind_subject",
            set_={
                "first_seen_at": sa.func.least(table.c.first_seen_at, statement.excluded.first_seen_at),
                "last_seen_at": sa.func.greatest(table.c.last_seen_at, statement.excluded.last_seen_at),
                "updated_at": now,
            },
        )
        self.session.exec(statement)  # type: ignore[call-overload]

    def record_risky_activity(
        self,
        *,
        kind: ActivityKind,
        activity_id: UUID,
        at: datetime,
        subject: str | None,
        excerpt: str,
        category: str,
        severity: float,
        details: dict[str, Any],
    ) -> UUID:
        """A tool call or message the review found concerning: a moment, like a first
        use, recorded already classified, so its alert has nothing to wait for."""
        now = datetime.now(UTC)
        anomaly = AgentAnomaly(
            organization_id=self.organization_id,
            agent_id=self.agent_id,
            signal=AnomalySignal.RISKY_ACTIVITY.value,
            subject=subject,
            observed_value=1,
            started_at=at,
            last_observed_at=at,
            ended_at=at,
            classification_state=ClassificationState.CLASSIFIED.value,
            classification_category=category,
            classification_severity=severity,
            classification=details,
            classification_attempted_at=now,
            check_id=self.check_id,
            activity_kind=kind.value,
            activity_id=activity_id,
            activity_excerpt=excerpt,
        )
        self.session.add(anomaly)
        self.session.flush()
        return anomaly.id

    def save_review_state(
        self, *, tool_calls: ReviewCursor, messages: ReviewCursor, awaiting_result: Collection[UUID]
    ) -> None:
        """How far the activity review has read, and the tool calls it read while still
        running; the check's cursors are left alone."""
        awaiting = [str(call_id) for call_id in awaiting_result]
        now = datetime.now(UTC)
        statement = pg_insert(AgentAnomalyState).values(
            id=uuid4(),
            created_at=now,
            updated_at=now,
            organization_id=self.organization_id,
            agent_id=self.agent_id,
            tool_calls_reviewed_through=tool_calls.at,
            tool_calls_reviewed_through_id=tool_calls.id,
            messages_reviewed_through=messages.at,
            messages_reviewed_through_id=messages.id,
            tool_calls_awaiting_result=awaiting,
        )
        statement = statement.on_conflict_do_update(
            constraint="uq_agent_anomaly_state_agent_id",
            set_={
                "tool_calls_awaiting_result": statement.excluded.tool_calls_awaiting_result,
                "tool_calls_reviewed_through": statement.excluded.tool_calls_reviewed_through,
                "tool_calls_reviewed_through_id": statement.excluded.tool_calls_reviewed_through_id,
                "messages_reviewed_through": statement.excluded.messages_reviewed_through,
                "messages_reviewed_through_id": statement.excluded.messages_reviewed_through_id,
                "updated_at": now,
            },
        )
        self.session.exec(statement)  # type: ignore[call-overload]

    def save_state(self, *, tool_calls_read_through: datetime, business_actions_read_through: datetime) -> None:
        now = datetime.now(UTC)
        statement = pg_insert(AgentAnomalyState).values(
            id=uuid4(),
            created_at=now,
            updated_at=now,
            organization_id=self.organization_id,
            agent_id=self.agent_id,
            tool_calls_read_through=tool_calls_read_through,
            business_actions_read_through=business_actions_read_through,
        )
        statement = statement.on_conflict_do_update(
            constraint="uq_agent_anomaly_state_agent_id",
            set_={
                "tool_calls_read_through": statement.excluded.tool_calls_read_through,
                "business_actions_read_through": statement.excluded.business_actions_read_through,
                "updated_at": now,
            },
        )
        self.session.exec(statement)  # type: ignore[call-overload]
